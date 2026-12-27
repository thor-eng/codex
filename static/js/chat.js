/* ============================================================
   static/js/chat.js — Chat page interactivity
   ============================================================

   RESPONSIBILITIES:
     1. Load existing conversation history on page load.
     2. Send user messages to /chat/<id>/message via fetch().
     3. Render Gemini's markdown-formatted answer with marked.js.
     4. Show source-file badges under each AI response.
     5. Auto-resize the textarea as the user types.
     6. Handle Enter key (send) vs. Shift+Enter (newline).
     7. Switch between conversation sessions (sidebar).
     8. Create new conversation sessions.
     9. Pre-fill chat input from URL param ?q=<question>.
     10. Auto-scroll to the bottom of the messages container.

   FLOW:
     Page loads
       → readDataAttributes()   — read project_id & session_id from HTML
       → loadSession()          — GET /chat/<id>/history, render messages

     User types + presses Enter
       → sendMessage()          — validate, render user bubble, POST to Flask
       → showTypingIndicator()  — show animated dots
       → Flask runs RAG pipeline, returns { answer, sources }
       → hideTypingIndicator()
       → renderAssistantMessage(answer, sources)
       → scrollToBottom()

   ============================================================ */

"use strict";

/* ============================================================
   CONSTANTS read from the hidden <div id="chatData"> in chat.html.
   This is the clean way to pass Python/Jinja2 values to JavaScript
   without embedding them directly as JS literals (avoids XSS). */

const chatData  = document.getElementById("chatData");

// data-project-id is set by Jinja2: data-project-id="{{ project.id }}"
const PROJECT_ID = parseInt(chatData.dataset.projectId);

// data-session-id is set by Jinja2: data-session-id="{{ session.id }}"
let   SESSION_ID = parseInt(chatData.dataset.sessionId) || null;


/* ============================================================
   DOM REFERENCES */

const messagesContainer = document.getElementById("messagesContainer");
const welcomeMessage    = document.getElementById("welcomeMessage");
const queryInput        = document.getElementById("queryInput");
const sendBtn           = document.getElementById("sendBtn");
const typingIndicator   = document.getElementById("typingIndicator");
const charCount         = document.getElementById("charCount");
const chatTitle         = document.getElementById("chatTitle");


/* ============================================================
   INITIALISATION — runs when the DOM is fully parsed */

document.addEventListener("DOMContentLoaded", function () {

    // Load existing messages for the current session.
    if (SESSION_ID) {
        loadSession(PROJECT_ID, SESSION_ID);
    }

    // ---- Pre-fill from URL query param ----
    // e.g. /chat/7?q=Show+all+API+routes
    const urlParams = new URLSearchParams(window.location.search);
    const prefilledQ = urlParams.get("q");
    if (prefilledQ) {
        queryInput.value = prefilledQ;
        charCount.textContent = prefilledQ.length;
        autoResizeTextarea();
        // Auto-send the prefilled question after a short delay.
        setTimeout(sendMessage, 300);
    }

    // Set up textarea auto-resize on input.
    queryInput.addEventListener("input", function () {
        autoResizeTextarea();
        charCount.textContent = this.value.length;
    });

    // ---- Keyboard shortcut ----
    // Enter → send message.
    // Shift+Enter → insert a newline (default textarea behaviour).
    queryInput.addEventListener("keydown", function (e) {
        if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();   // Prevent form submission / default Enter
            sendMessage();
        }
    });
});


/* ============================================================
   FUNCTION: sendMessage
   Main function triggered by Enter key or Send button click.

   FLOW:
     1. Read and validate input.
     2. Append user message bubble to DOM.
     3. Clear input.
     4. Show typing indicator.
     5. POST to Flask /chat/<id>/message.
     6. On response: hide indicator, render assistant message.
   ============================================================ */

async function sendMessage() {

    // Read and trim the user's query.
    const query = queryInput.value.trim();

    // Don't send empty messages.
    if (!query) return;

    // Hide the welcome placeholder (only needed for the first message).
    if (welcomeMessage) {
        welcomeMessage.style.display = "none";
    }

    // ---- Render user message bubble immediately ----
    // We don't wait for the server; the UI feels instant.
    appendMessage("user", query, null, new Date().toISOString());

    // ---- Clear the input and resize ----
    queryInput.value = "";
    charCount.textContent = "0";
    autoResizeTextarea();

    // ---- Disable send button while waiting for AI ----
    sendBtn.disabled = true;
    queryInput.disabled = true;

    // ---- Show the typing dots animation ----
    showTypingIndicator();
    scrollToBottom();

    try {
        // ---- POST to Flask ----
        // Body: JSON with the user's query and current session id.
        const response = await fetch(`/chat/${PROJECT_ID}/message`, {
            method: "POST",
            headers: {
                "Content-Type": "application/json",  // Tell Flask to parse as JSON
            },
            body: JSON.stringify({
                query:      query,
                session_id: SESSION_ID,   // null if first message (Flask creates session)
            }),
        });

        const data = await response.json();

        if (!response.ok) {
            // Flask returned an error (e.g., 404 for missing index).
            throw new Error(data.error || "Server error.");
        }

        // ---- Update session_id if Flask created a new one ----
        // This happens on the very first message.
        if (data.session_id && data.session_id !== SESSION_ID) {
            SESSION_ID = data.session_id;
            // Update the URL without reloading so the browser history is correct.
            history.replaceState(null, "", `/chat/${PROJECT_ID}?session=${SESSION_ID}`);
        }

        // ---- Render the assistant's answer ----
        hideTypingIndicator();
        appendMessage("assistant", data.answer, data.sources, new Date().toISOString());

    } catch (err) {
        // Network error or server error.
        hideTypingIndicator();
        appendMessage(
            "assistant",
            `❌ **Error:** ${err.message}\n\nPlease check your API key and try again.`,
            null,
            new Date().toISOString()
        );
    } finally {
        // Always re-enable input so user can send another message.
        sendBtn.disabled = false;
        queryInput.disabled = false;
        queryInput.focus();
        scrollToBottom();
    }
}


/* ============================================================
   FUNCTION: appendMessage
   Creates and inserts a message bubble into the DOM.

   Args:
     role    — "user" | "assistant"
     content — Raw text content (markdown for assistant)
     sources — Array of source objects (only for assistant messages)
     time    — ISO timestamp string
   ============================================================ */

function appendMessage(role, content, sources, time) {

    // Create the outer wrapper.
    const wrapper = document.createElement("div");
    wrapper.className = `message ${role}`;

    // ---- Avatar ----
    const avatar = document.createElement("div");
    avatar.className = "message-avatar";
    avatar.textContent = role === "user" ? "👤" : "🤖";

    // ---- Bubble body ----
    const bubble = document.createElement("div");
    bubble.className = "message-bubble";

    // ---- Content div ----
    const contentDiv = document.createElement("div");
    contentDiv.className = "message-content";

    if (role === "assistant") {
        // Parse Markdown → HTML using marked.js (loaded via CDN in base.html).
        // marked.parse() converts **bold**, ```code```, # headings, etc. to HTML.
        contentDiv.innerHTML = marked.parse(content);

        // Apply syntax highlighting to code blocks.
        // hljs.highlightAll() finds <pre><code> elements and highlights them.
        // We call it after inserting to ensure the DOM is ready.
        requestAnimationFrame(function () {
            contentDiv.querySelectorAll("pre code").forEach(function (block) {
                hljs.highlightElement(block);
            });
        });

    } else {
        // User messages: plain text (escape HTML to prevent XSS).
        contentDiv.textContent = content;
    }

    bubble.appendChild(contentDiv);

    // ---- Source badges (only for assistant messages with sources) ----
    if (role === "assistant" && sources && sources.length > 0) {
        const sourcesDiv = document.createElement("div");
        sourcesDiv.className = "sources-container";

        // Label
        const label = document.createElement("small");
        label.className = "text-muted d-block mb-1";
        label.innerHTML = `<i class="bi bi-file-code me-1"></i>Referenced files:`;
        sourcesDiv.appendChild(label);

        // One badge per source
        sources.forEach(function (src) {
            const badge = document.createElement("span");
            badge.className = "source-badge";
            // Show file name + line number.
            // src.file is the display path set by rag/chain._make_display_path()
            badge.innerHTML = `
                <span class="source-badge-icon">📄</span>
                ${escapeHtml(src.file)}
                <span class="text-muted ms-1">:${src.start_line}</span>
            `;
            // Hovering shows the full file path as a tooltip.
            badge.title = `${src.file}:${src.start_line}\n\n${src.snippet}`;
            sourcesDiv.appendChild(badge);
        });

        bubble.appendChild(sourcesDiv);
    }

    // ---- Timestamp ----
    const timeDiv = document.createElement("div");
    timeDiv.className = "message-time";
    timeDiv.textContent = formatTime(time);
    bubble.appendChild(timeDiv);

    // ---- Assemble and insert ----
    if (role === "user") {
        wrapper.appendChild(bubble);
        wrapper.appendChild(avatar);
    } else {
        wrapper.appendChild(avatar);
        wrapper.appendChild(bubble);
    }

    messagesContainer.appendChild(wrapper);
    scrollToBottom();
}


/* ============================================================
   FUNCTION: loadSession
   Load and render historical messages for a given session.
   Called on page load and when user clicks a session in the sidebar.

   Args:
     projectId — integer project id
     sessionId — integer session id
   ============================================================ */

async function loadSession(projectId, sessionId) {
    try {
        // GET /chat/<project_id>/history?session_id=<session_id>
        const res  = await fetch(
            `/chat/${projectId}/history?session_id=${sessionId}`
        );
        const data = await res.json();

        // Clear existing messages from the DOM.
        messagesContainer.innerHTML = "";

        if (!data.messages || data.messages.length === 0) {
            // No messages yet — show the welcome prompt.
            if (welcomeMessage) {
                welcomeMessage.style.display = "";
                messagesContainer.appendChild(welcomeMessage);
            }
            return;
        }

        // Hide the welcome prompt since we have real messages.
        if (welcomeMessage) {
            welcomeMessage.style.display = "none";
        }

        // Render each historical message in order.
        data.messages.forEach(function (msg) {
            appendMessage(msg.role, msg.content, msg.sources, msg.created_at);
        });

        // Update the chat title in the header.
        if (data.session && chatTitle) {
            chatTitle.textContent = data.session.title;
        }

        // Update the active session id.
        SESSION_ID = sessionId;

        // Update sidebar: mark this session as active.
        document.querySelectorAll(".session-item").forEach(function (el) {
            el.classList.remove("active");
        });
        const activeItem = document.getElementById(`session-${sessionId}`);
        if (activeItem) activeItem.classList.add("active");

        scrollToBottom();

    } catch (err) {
        console.error("Failed to load session:", err);
    }
}


/* ============================================================
   FUNCTION: newConversation
   Create a new blank chat session via POST to Flask.
   The sidebar is updated and the messages panel is cleared.

   Args:
     projectId — integer project id
   ============================================================ */

async function newConversation(projectId) {
    try {
        // POST /chat/<id>/new-session — Flask creates a ChatSession row.
        const res  = await fetch(`/chat/${projectId}/new-session`, {
            method: "POST",
        });
        const data = await res.json();

        if (!data.session_id) throw new Error("Failed to create session.");

        // Update local session id.
        SESSION_ID = data.session_id;

        // Clear the messages panel and show the welcome prompt.
        messagesContainer.innerHTML = "";
        if (welcomeMessage) {
            welcomeMessage.style.display = "";
            messagesContainer.appendChild(welcomeMessage);
        }

        // Reset chat header title.
        if (chatTitle) chatTitle.textContent = "New Conversation";

        // Add new session item to sidebar.
        const sessionList = document.getElementById("sessionList");
        const newItem = document.createElement("div");
        newItem.className = "session-item active";
        newItem.id = `session-${SESSION_ID}`;
        newItem.onclick = function () { loadSession(projectId, SESSION_ID); };
        newItem.innerHTML = `<i class="bi bi-chat-left-text me-2"></i>
            <span class="session-title">New Conversation</span>`;

        // Remove active class from all other sessions.
        document.querySelectorAll(".session-item").forEach(function (el) {
            el.classList.remove("active");
        });

        // Prepend new session to the top of the list.
        sessionList.insertBefore(newItem, sessionList.firstChild);

        queryInput.focus();

    } catch (err) {
        console.error("Error creating new session:", err);
    }
}


/* ============================================================
   FUNCTION: askSuggestion
   Fill the chat input with a pre-written question from a sidebar
   chip and automatically send it.

   Args:
     text — the pre-written question string
   ============================================================ */

function askSuggestion(text) {
    queryInput.value = text;
    charCount.textContent = text.length;
    autoResizeTextarea();
    sendMessage();
}


/* ============================================================
   UTILITY FUNCTIONS
   ============================================================ */

/** Show the animated typing indicator (3 bouncing dots). */
function showTypingIndicator() {
    if (typingIndicator) {
        typingIndicator.classList.remove("d-none");
    }
}

/** Hide the typing indicator. */
function hideTypingIndicator() {
    if (typingIndicator) {
        typingIndicator.classList.add("d-none");
    }
}

/** Scroll the messages container to the very bottom. */
function scrollToBottom() {
    if (messagesContainer) {
        // scrollTop = scrollHeight scrolls all the way down.
        messagesContainer.scrollTop = messagesContainer.scrollHeight;
    }
}

/**
 * Auto-resize the textarea to fit its content.
 * Resets height to "auto" first so shrinking works correctly.
 */
function autoResizeTextarea() {
    queryInput.style.height = "auto";
    // scrollHeight is the actual content height.
    queryInput.style.height = Math.min(queryInput.scrollHeight, 150) + "px";
}

/**
 * Format an ISO timestamp string into a short local time.
 * e.g. "2026-07-22T00:30:00.000Z" → "12:30 AM"
 */
function formatTime(isoString) {
    if (!isoString) return "";
    const date = new Date(isoString);
    return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

/**
 * Escape HTML special characters to prevent XSS in user-provided text.
 * Only used for user messages (rendered as textContent normally, but
 * used here for badge tooltips which go into title attributes).
 */
function escapeHtml(str) {
    return (str || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");
}
