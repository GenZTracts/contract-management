import os

# Must be set before app.main is imported: the app refuses to start without it.
os.environ["SECRET_KEY"] = "test-only-secret-key-not-for-real-use-0123456789"
os.environ.pop("SESSION_HTTPS_ONLY", None)
# Present but empty, so load_dotenv() cannot pull a demo bypass in from a local .env.
os.environ["DEMO_AUTO_LOGIN"] = ""
