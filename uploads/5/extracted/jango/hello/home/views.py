from django.shortcuts import render , HttpResponse


# Create your views here.
def login(request):
    return render(request , "login.html")

def register(request):
    if request.method == "POST":
        username = request.POST['username']
        password = request.POST['password']
        
        # Save user to database
        user = User.objects.create_user(username=username, password=password)
        user.save()

        return redirect('login')  # After successful registration
    return render(request, "register.html")
