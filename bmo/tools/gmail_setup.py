"""
Connect BMO to Gmail, read-only. Run once on the Pi, from the project folder:

    python bmo/tools/gmail_setup.py            (opens a browser on the Pi's screen)
    python bmo/tools/gmail_setup.py --manual   (over SSH: open the link anywhere)

You need data/gmail_credentials.json first: a Google Cloud OAuth client of type
"Desktop app" (the README's Gmail section has the steps). This writes the login to
data/gmail_token.json and adds the "gmail" MCP server to config.json.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from bmo.paths import CONFIG_PATH, GMAIL_CREDENTIALS, GMAIL_TOKEN, PROJECT_ROOT  # noqa: E402

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
PORT = 8765
SERVER = os.path.join(PROJECT_ROOT, "bmo", "mcp_servers", "gmail.py")

STEPS = f"""
No Google login client yet. Make one (5 minutes, free):

 1. Open https://console.cloud.google.com/ and create a project (any name, e.g. "BMO").
 2. APIs & Services > Library: search "Gmail API" and press Enable.
 3. Google Auth Platform (OAuth consent screen) > Get started: app name "BMO",
    your email, audience "External". Under Audience, add your Gmail address as a
    test user, then press "Publish app" (In production). In "Testing" Google
    logs BMO out every 7 days.
 4. Clients > Create client > Application type "Desktop app" > Create, then
    Download JSON.
 5. Copy that file to the Pi as:
      {GMAIL_CREDENTIALS}
 6. Run this script again.
"""


def _check_client():
    if not os.path.exists(GMAIL_CREDENTIALS):
        print(STEPS)
        sys.exit(1)
    with open(GMAIL_CREDENTIALS) as f:
        kind = next(iter(json.load(f)), "")
    if kind != "installed":
        print(f"{GMAIL_CREDENTIALS} is a '{kind}' client. Make one of type "
              f"\"Desktop app\" instead (step 4 below).\n" + STEPS)
        sys.exit(1)


def _login(manual):
    from google_auth_oauthlib.flow import InstalledAppFlow
    # Google may return the scopes in another order or with extras; that is fine.
    os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"
    if not manual:
        flow = InstalledAppFlow.from_client_secrets_file(GMAIL_CREDENTIALS, SCOPES)
        print("A browser window opens on the Pi: pick your Google account and allow "
              "\"read your email\". (Google warns the app isn't verified: press "
              "Advanced > Go to BMO. It's your own app.)")
        return flow.run_local_server(port=PORT, open_browser=True, access_type="offline",
                                     prompt="consent",
                                     success_message="BMO is connected to Gmail. You can close this tab.")
    flow = InstalledAppFlow.from_client_secrets_file(GMAIL_CREDENTIALS, SCOPES,
                                                     redirect_uri=f"http://localhost:{PORT}/")
    url, _ = flow.authorization_url(access_type="offline", prompt="consent")
    print("\n1. Open this link in a browser on any device:\n\n" + url)
    print("\n2. Pick your Google account and allow \"read your email\". (Google warns the app "
          "isn't verified: press Advanced > Go to BMO. It's your own app.)")
    print("3. The browser then fails to open a 'localhost' page. That's expected: copy the "
          "whole address from the address bar and paste it here.\n")
    pasted = input("Address: ").strip()
    os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"   # the redirect is plain http://localhost
    if "://" in pasted:
        flow.fetch_token(authorization_response=pasted)
    else:
        flow.fetch_token(code=pasted)
    return flow.credentials


def _add_to_config():
    with open(CONFIG_PATH) as f:
        cfg = json.load(f)
    servers = cfg.setdefault("mcp_servers", {})
    if "gmail" in servers:
        return False
    servers["gmail"] = {"command": sys.executable, "args": [SERVER], "timeout": 30}
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    os.replace(tmp, CONFIG_PATH)
    return True


def main():
    _check_client()
    creds = _login(manual="--manual" in sys.argv or not os.environ.get("DISPLAY"))
    os.makedirs(os.path.dirname(GMAIL_TOKEN), exist_ok=True)
    fd = os.open(GMAIL_TOKEN, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(creds.to_json())

    import requests
    if _add_to_config():
        print("Added the gmail server to config.json.")
    r = requests.get("https://gmail.googleapis.com/gmail/v1/users/me/profile",
                     headers={"Authorization": f"Bearer {creds.token}"}, timeout=15)
    if r.status_code != 200:
        try:
            why = r.json()["error"]["message"]
        except Exception:
            why = r.text[:300]
        print(f"\nLogged in, but Gmail answered {r.status_code}: {why}\n"
              "Fix that in the Google Cloud console (usually: enable the Gmail API), "
              "then restart BMO. No need to log in again.")
        sys.exit(1)
    print(f"\nConnected, read-only, to {r.json().get('emailAddress')}.")
    print("Restart BMO, then ask: \"شو آخر الإيميلات؟\" or \"any new emails?\"")


if __name__ == "__main__":
    main()
