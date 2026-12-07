from safeyatra.web import create_app
import os

app = create_app(data_root=os.environ.get("SAFETYATRA_ASSET_ROOT"))

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
