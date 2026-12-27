/* ============================================================
   static/js/upload.js — Upload page interactivity
   ============================================================

   RESPONSIBILITIES:
     1. Drag-and-drop file handling on the drop zone.
     2. File input "Choose File" button integration.
     3. File size/type validation in the browser (before sending).
     4. Async file upload via fetch() (no page reload).
     5. Progress polling — calls /upload/status/<id> every 2s.
     6. Redirect to /chat/<id> on successful indexing.

   FLOW:
     User drops / selects ZIP
       → showFilePreview()     — update UI to show filename + size
       → enable Upload button
     User clicks "Analyse Codebase"
       → uploadFile()          — POST to /upload/ via fetch()
       → Flask returns { project_id, status_url }
       → startPolling(project_id) — setInterval polls every 2s
       → /upload/status/<id> returns { status, project }
       → when status === "ready": redirect to /chat/<id>
       → when status === "error": show error message

   ============================================================ */

"use strict";   // Enable strict mode: catches common JS mistakes early

/* ============================================================
   DOM ELEMENT REFERENCES
   Cached once on load to avoid repeated document.getElementById calls. */

const dropZone    = document.getElementById("dropZone");
const dropContent = document.getElementById("dropContent");
const filePreview = document.getElementById("filePreview");
const fileInput   = document.getElementById("fileInput");
const uploadBtn   = document.getElementById("uploadBtn");
const uploadForm  = document.getElementById("uploadForm");
const uploadProg  = document.getElementById("uploadProgress");
const progressBar = document.getElementById("progressBar");
const progressLabel = document.getElementById("progressLabel");
const progressSteps = document.getElementById("progressSteps");
const fileNameEl  = document.getElementById("fileName");
const fileSizeEl  = document.getElementById("fileSize");

/* Selected file reference — set when user picks or drops a file. */
let selectedFile = null;

/* Polling interval ID — stored so we can clearInterval() when done. */
let pollInterval = null;


/* ============================================================
   DRAG-AND-DROP EVENTS
   ============================================================
   The browser fires these events as the user drags a file
   over the drop zone.  We prevent default behaviour
   (opening the file in the browser) and handle it ourselves.
   ============================================================ */

// dragover fires continuously while a dragged item is over the element.
// We must call preventDefault() to allow the "drop" event to fire.
dropZone.addEventListener("dragover", function (e) {
    e.preventDefault();
    e.stopPropagation();
    dropZone.classList.add("drag-over");   // Visual highlight (CSS)
});

// dragleave fires when the cursor leaves the drop zone.
dropZone.addEventListener("dragleave", function (e) {
    e.preventDefault();
    e.stopPropagation();
    dropZone.classList.remove("drag-over");
});

// drop fires when the user releases the mouse button over the drop zone.
dropZone.addEventListener("drop", function (e) {
    e.preventDefault();
    e.stopPropagation();
    dropZone.classList.remove("drag-over");

    // e.dataTransfer.files is a FileList object.
    // We only accept the first file (single upload).
    const files = e.dataTransfer.files;
    if (files.length > 0) {
        handleFileSelection(files[0]);
    }
});

// Clicking the drop zone also opens the hidden file input.
dropZone.addEventListener("click", function () {
    // Don't re-trigger when clicking inside the input/label.
    if (!selectedFile) {
        fileInput.click();
    }
});


/* ============================================================
   FILE INPUT CHANGE EVENT
   Fires when user selects a file via the "Choose File" button. */

fileInput.addEventListener("change", function () {
    if (this.files.length > 0) {
        handleFileSelection(this.files[0]);
    }
});


/* ============================================================
   FUNCTION: handleFileSelection
   Validate the selected file and update the UI.

   Args:
       file — A File object from either drag-drop or file input. */

function handleFileSelection(file) {
    // Validate: must be a ZIP file.
    if (!file.name.toLowerCase().endsWith(".zip")) {
        showError("Please select a .zip file.");
        return;
    }

    // Validate: max 100 MB (mirrors server-side Config.MAX_CONTENT_LENGTH).
    const MAX_SIZE = 100 * 1024 * 1024;   // 100 MB in bytes
    if (file.size > MAX_SIZE) {
        showError("File is too large. Maximum size is 100 MB.");
        return;
    }

    // Store reference to the file for use in uploadFile().
    selectedFile = file;

    // ---- Update the drop zone UI ----
    dropContent.classList.add("d-none");    // Hide the initial drop prompt
    filePreview.classList.remove("d-none"); // Show the file preview

    fileNameEl.textContent = file.name;
    fileSizeEl.textContent = formatFileSize(file.size);

    // Enable the upload button.
    uploadBtn.disabled = false;
    uploadBtn.innerHTML = `<i class="bi bi-rocket-takeoff me-2"></i>Analyse Codebase`;
}


/* ============================================================
   FORM SUBMIT — triggers the upload
   We intercept the form submit and use fetch() instead of
   the default browser form submission (which would reload the page). */

uploadForm.addEventListener("submit", function (e) {
    e.preventDefault();   // Stop the default form POST
    if (selectedFile) {
        uploadFile();
    }
});


/* ============================================================
   FUNCTION: uploadFile
   Sends the ZIP to Flask via multipart/form-data POST. */

async function uploadFile() {
    if (!selectedFile) return;

    // ---- Build FormData ----
    // FormData mimics a multipart/form-data browser form submit.
    // "file" matches the name expected by Flask's request.files["file"].
    const formData = new FormData();
    formData.append("file", selectedFile);

    // ---- Update UI: show progress section ----
    uploadBtn.disabled = true;
    uploadBtn.innerHTML = `<span class="spinner-border spinner-border-sm me-2"></span>Uploading…`;
    uploadProg.classList.remove("d-none");   // Show progress card
    setProgress(10, "Uploading file to server…");
    addStep("Uploading ZIP file…", "active");

    try {
        // ---- POST to /upload/ ----
        // Flask's upload_bp.upload_zip() receives this.
        const response = await fetch("/upload/", {
            method: "POST",
            body: formData,
            // Do NOT set Content-Type header — the browser sets it
            // automatically with the correct boundary for multipart.
        });

        // Parse the JSON response from Flask.
        const data = await response.json();

        if (!response.ok) {
            // Flask returned an error (e.g., invalid file type).
            throw new Error(data.error || "Upload failed.");
        }

        // ---- Upload succeeded: start polling ----
        completeStep("ZIP uploaded ✓");
        addStep("Extracting files…", "active");
        setProgress(25, "Extracting and analysing files…");

        // data.project_id is the DB primary key assigned by Flask.
        startPolling(data.project_id);

    } catch (err) {
        showError(`Upload error: ${err.message}`);
        resetUploadUI();
    }
}


/* ============================================================
   FUNCTION: startPolling
   Polls /upload/status/<project_id> every 2 seconds until
   the status is "ready" or "error".

   Args:
       projectId — integer project DB id returned by Flask. */

function startPolling(projectId) {
    let step = 0;
    const steps = [
        { msg: "Reading source files…",       pct: 40 },
        { msg: "Generating embeddings…",      pct: 55 },
        { msg: "Building FAISS vector index…",pct: 70 },
        { msg: "Running architecture analysis…", pct: 85 },
        { msg: "Finalising…",                  pct: 95 },
    ];

    // setInterval calls our function every 2000ms (2 seconds).
    pollInterval = setInterval(async function () {
        try {
            // GET /upload/status/<id> — Flask returns { status, project }
            const res  = await fetch(`/upload/status/${projectId}`);
            const data = await res.json();

            // Advance the UI progress step animation.
            if (step < steps.length) {
                setProgress(steps[step].pct, steps[step].msg);
                addStep(steps[step].msg, "active");
                step++;
            }

            if (data.status === "ready") {
                // ---- Indexing complete! ----
                clearInterval(pollInterval);  // Stop polling
                setProgress(100, "Complete! Redirecting to chat…");
                completeStep("Indexing complete ✓");

                // Short delay so user can see the "complete" state before redirect.
                setTimeout(function () {
                    window.location.href = `/chat/${projectId}`;
                }, 800);

            } else if (data.status === "error") {
                // ---- Indexing failed ----
                clearInterval(pollInterval);
                const errMsg = data.project?.error_message || "Processing failed.";
                showError(`Indexing error: ${errMsg}`);
                resetUploadUI();
            }
            // status === "processing": keep polling (do nothing extra)

        } catch (err) {
            // Network error while polling — keep trying.
            console.error("Polling error:", err);
        }
    }, 2000);   // Poll every 2 seconds
}


/* ============================================================
   UI HELPER FUNCTIONS
   ============================================================ */

/**
 * Update the Bootstrap progress bar and label text.
 * @param {number} pct   — 0-100 percentage
 * @param {string} label — text label to show next to spinner
 */
function setProgress(pct, label) {
    progressBar.style.width = `${pct}%`;
    progressBar.setAttribute("aria-valuenow", pct);
    progressLabel.textContent = label;
}

/**
 * Append a step item to the progress steps list.
 * @param {string} text   — step description
 * @param {string} status — "active" | "done" | ""
 */
function addStep(text, status = "") {
    // Remove "active" class from previous step.
    const prev = progressSteps.querySelector(".active");
    if (prev) {
        prev.classList.remove("active");
        prev.classList.add("done");
        prev.innerHTML = `✓ ${prev.dataset.text}`;
    }

    const div = document.createElement("div");
    div.className = `step-item ${status}`;
    div.dataset.text = text;
    div.innerHTML = status === "active"
        ? `<span class="spinner-border spinner-border-sm me-1" style="width:10px;height:10px;"></span> ${text}`
        : text;
    progressSteps.appendChild(div);
}

/** Mark the last active step as complete. */
function completeStep(text) {
    const active = progressSteps.querySelector(".active");
    if (active) {
        active.classList.remove("active");
        active.classList.add("done");
        active.innerHTML = `✓ ${text}`;
    } else {
        addStep(text, "done");
    }
}

/** Show a dismissible Bootstrap error alert above the form. */
function showError(message) {
    const alertDiv = document.createElement("div");
    alertDiv.className = "alert alert-danger alert-dismissible fade show mt-3";
    alertDiv.innerHTML = `
        <i class="bi bi-exclamation-triangle me-2"></i>${message}
        <button type="button" class="btn-close" data-bs-dismiss="alert"></button>
    `;
    // Insert the alert before the upload form.
    uploadForm.parentNode.insertBefore(alertDiv, uploadForm);
}

/** Reset the upload UI back to its initial state after an error. */
function resetUploadUI() {
    uploadBtn.disabled = false;
    uploadBtn.innerHTML = `<i class="bi bi-rocket-takeoff me-2"></i>Analyse Codebase`;
}

/**
 * Format raw byte count into a human-readable string.
 * e.g. 1572864 → "1.5 MB"
 */
function formatFileSize(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
