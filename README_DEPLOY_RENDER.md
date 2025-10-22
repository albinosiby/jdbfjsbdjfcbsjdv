Deploying to Render

1) Create a new Web Service on Render (Python 3) and connect your repo.

2) In Render's dashboard, set these Environment Variables:
   - FIREBASE_SERVICE_JSON : the full JSON contents of your Firebase service account (as a single-line JSON string). If you prefer, base64-encode it and use the same variable — the app will try to base64-decode automatically.
   - SECRET_KEY : a secret string for Flask session security.

3) Build and Start Commands:
   - Render will use the `Procfile` and `requirements.txt` automatically. No extra commands required.

4) Port: Render sets the `$PORT` env var. The included Procfile starts gunicorn binding to that port.

Notes:
- For local development, you can create a `service.json` file in the project root containing your Firebase service account. The app will use it if `FIREBASE_SERVICE_JSON` is not set.
- Keep your service account secret. Do not commit it to source control.
