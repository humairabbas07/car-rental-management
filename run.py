import os
from waitress import serve

from app import create_app

app = create_app()

if __name__ == "__main__":
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "5050"))
    print(f"Rental Car WhatsApp Reminders running at http://localhost:{port}")
    print(f"To open from a phone on the same Wi-Fi, use http://<your-pc-ip>:{port}")
    serve(app, host=host, port=port, threads=4)
