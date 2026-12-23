"""
bmo_instagram_web.py — Playwright-based Instagram poster for BMO.
Uses a real headless Chromium browser so Instagram never blocks it.

How it works:
  1. First run: opens browser, logs in with credentials, saves cookies to disk
  2. Future runs: loads saved cookies — no login needed (lasts weeks)
  3. Posts feed photos and stories through the Instagram web UI

Needs the playwright package, and Chromium: sudo apt install chromium
"""

import os
import json
import time
import asyncio
import threading
import queue
from datetime import datetime

from bmo.paths import IG_COOKIES_FILE as COOKIES_FILE, IG_TMP_DIR as _IG_TMP_DIR
from bmo.storage import save_json
from bmo.log import get_log
from bmo.instagram import page_js
from bmo.instagram.story import StoryUpload

log = get_log("INSTAGRAM-WEB")

SYSTEM_CHROMIUM = "/usr/bin/chromium"
# The caption box: "Write a caption...", later "Add a caption...".
CAPTION_BOX = ("div[aria-label='Write a caption...'], div[aria-label='Add a caption...'], "
               "div[aria-label*='caption' i][contenteditable='true'], "
               "div[contenteditable='true'][role='textbox']")

USERNAME_FIELDS = ("input[name='username']", "input[autocomplete='username']",
                   "input[aria-label='Phone number, username, or email']", "input[type='text']")
PASSWORD_FIELDS = ("input[name='password']", "input[type='password']", "input[aria-label='Password']")

try:
    from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
    HAS_PLAYWRIGHT = True
except ImportError:
    HAS_PLAYWRIGHT = False
    log.warning("playwright not installed. Run: pip install playwright (and: sudo apt install chromium)")


class InstagramWebPoster:
    """
    Posts to Instagram using a real headless Chromium browser.
    No API tokens, no sessionid rotation — just cookies that last weeks.
    """

    IG_URL = "https://www.instagram.com"

    def __init__(self, username: str, password: str, headless: bool = True):
        self.username  = username
        self.password  = password
        self.headless  = True  # Force headless to be True as requested by user
        self.logged_in = False
        self._pw       = None
        self._browser  = None
        self._context  = None
        self._page     = None
        self._task_queue = queue.Queue()
        self._dispatcher_active = False
        os.makedirs(_IG_TMP_DIR, exist_ok=True)
        os.makedirs(os.path.dirname(COOKIES_FILE), exist_ok=True)

    # ── Browser lifecycle ─────────────────────────────────────────────────────
    def start(self):
        if not HAS_PLAYWRIGHT:
            return False
        try:
            log.info(f"Starting Playwright browser (headless={self.headless})...")
            self._pw = sync_playwright().start()

            # Use a real Android device fingerprint — Instagram barely detects this
            device = self._pw.devices["Pixel 5"]

            # Playwright's own Chromium can't decode H.264, and Instagram's uploader reads
            # the video in the browser: videos go through the system Chromium, which can.
            # It also stands in when Playwright's own was never downloaded.
            own = os.path.exists(self._pw.chromium.executable_path)
            exe = (SYSTEM_CHROMIUM if (getattr(self, "_need_video", False) or not own)
                   and os.path.exists(SYSTEM_CHROMIUM) else None)
            self._browser = self._pw.chromium.launch(
                headless=self.headless,
                executable_path=exe,
                args=[
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-blink-features=AutomationControlled",
                    "--disable-infobars",
                    "--disable-extensions",
                ],
            )
            self._context = self._browser.new_context(
                **device,                              # mobile viewport + UA
                locale="en-US",
                timezone_id="America/New_York",
                permissions=["notifications"],
                extra_http_headers={"Accept-Language": "en-US,en;q=0.9"},
            )

            # Patch navigator.webdriver to undefined (key anti-bot fix)
            self._context.add_init_script("""
                Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
                window.chrome = { runtime: {} };
            """)

            self._page = self._context.new_page()
            return True
        except Exception as e:
            log.warning(f"Browser start failed: {e}")
            return False


    def stop(self):
        if getattr(self, "_dispatcher_active", False):
            self._task_queue.put(None)
            time.sleep(0.5)
        try:
            if self._browser:
                self._browser.close()
            if self._pw:
                self._pw.stop()
        except Exception as e:
            log.warning(f"Closing the browser: {e}")

    # ── Cookie management ─────────────────────────────────────────────────────
    def _save_cookies(self):
        cookies = self._context.cookies()
        save_json(COOKIES_FILE, cookies, private=True)
        log.info(f"Cookies saved ({len(cookies)} cookies).")

    def _load_cookies(self) -> bool:
        if not os.path.exists(COOKIES_FILE):
            return False
        try:
            with open(COOKIES_FILE) as f:
                cookies = json.load(f)
            self._context.add_cookies(cookies)
            log.info(f"Loaded {len(cookies)} saved cookies.")
            return True
        except Exception as e:
            log.warning(f"Cookie load failed: {e}")
            return False

    def _is_logged_in(self, force_goto: bool = True):
        """Check if the current session is authenticated.
        Returns True/False when it could actually determine the state, or
        None if a transient error (network, timeout, ...) prevented checking
        — callers should NOT treat None the same as a confirmed logout."""
        try:
            # 1. Fast check: is sessionid in our cookies?
            cookies = self._context.cookies()
            has_session = any(c.get("name") == "sessionid" for c in cookies)
            if not has_session:
                return False

            if force_goto:
                # 2. Visual check: go to home page and make sure login prompts are gone
                self._page.goto(self.IG_URL, timeout=15000)
                time.sleep(2)

            # If we are on the login page, we are not logged in
            if "accounts/login" in self._page.url:
                return False

            # Anything from a sign-in screen means we're NOT logged in. Newer Instagram
            # shows "Continue as <name>" / "Use another profile" with no "Log in" button.
            for sel in ("button:has-text('Log in')", "text='Log in'", "text='Use another profile'",
                        "text='Create new account'", "input[name='password']"):
                if self._page.locator(sel).count() > 0:
                    return False

            return True
        except Exception as e:
            log.warning(f"Login check failed (transient?): {e}")
            return None

    # ── Login ─────────────────────────────────────────────────────────────────
    def login(self) -> bool:
        """Log in and save cookies. Returns True on success."""
        log.info("Logging in via browser...")
        try:
            page = self._page
            page.goto(f"{self.IG_URL}/accounts/login/", timeout=30000,
                      wait_until="domcontentloaded")
            time.sleep(5)  # let JS render fully
            self._accept_cookies(page)

            # Save debug screenshot so we can see what loaded
            shot = os.path.join(_IG_TMP_DIR, "ig_login_debug.png")
            page.screenshot(path=shot)
            log.info(f"Debug screenshot: {shot}")

            if not self._fill_in(page, USERNAME_FIELDS, self.username, timeout=8000):
                page.screenshot(path=shot)
                log.warning(f"Could not find login form. See: {shot}")
                return False
            password_field = self._fill_in(page, PASSWORD_FIELDS, self.password, timeout=5000)
            if not password_field:
                log.warning("Could not find password field.")
                return False
            self._submit_login(page, password_field)

            time.sleep(5)  # let JS process any post-login screens
            page.screenshot(path=shot)
            log.info(f"Post-login screenshot: {shot}")
            self._explain_login_problem(page, shot)
            self._dismiss_login_dialogs(page)

            # First without interrupting redirects, then with a fresh look at the home page
            if self._is_logged_in(force_goto=False) or self._is_logged_in(force_goto=True):
                self._save_cookies()
                self.logged_in = True
                log.info("✓ Login successful! Cookies saved.")
                return True
            log.error("Still not logged in after submit.")
            return False
        except Exception as e:
            log.error(f"Login error: {e}")
            return False

    def _accept_cookies(self, page):
        """The cookie consent wall, if there is one."""
        for label in ["Allow all cookies", "Accept all", "Allow essential and optional cookies"]:
            try:
                btn = page.locator(f"button:has-text('{label}')").first
                if btn.is_visible(timeout=2000):
                    btn.click()
                    log.info(f"Dismissed cookie consent: {label}")
                    time.sleep(2)
                    break
            except Exception as e:
                log.debug(f"Cookie consent {label!r}: {e}")

    def _fill_in(self, page, selectors, text, timeout):
        """Type into the first of these fields that exists. Returns its selector, or None."""
        for sel in selectors:
            try:
                page.wait_for_selector(sel, timeout=timeout)
            except Exception:
                continue            # Instagram names its fields differently now and then: try the next
            log.info(f"Found field: {sel}")
            page.click(sel)
            page.type(sel, text, delay=80)
            time.sleep(0.5)
            return sel
        return None

    def _submit_login(self, page, password_field):
        """Click "Log in", in three ways if need be, and wait for the next page."""
        for sel in [
            "button[type='submit']",
            "[type='submit']",
            "button:has-text('Log in')",
            "button:has-text('Log In')",
            "text='Log in'",
            "text='Log In'",
        ]:
            try:
                btn = page.locator(sel).first
                if btn.count() > 0:
                    log.info(f"Clicking login button: {sel}")
                    btn.click(force=True, timeout=3000)
                    break
            except Exception as e:
                log.warning(f"Failed clicking with selector {sel}: {e}")

        time.sleep(1)
        if "accounts/login" in page.url:
            log.info("Still on login page. Trying direct JavaScript click fallback...")
            try:
                clicked = page.evaluate(page_js.CLICK_LOG_IN)
                if clicked:
                    log.info(f"JS click fallback successfully triggered on: {clicked}")
                else:
                    log.warning("JS click fallback could not find any button.")
            except Exception as e:
                log.warning(f"JS click fallback error: {e}")

        time.sleep(1)
        if "accounts/login" in page.url:
            log.info("Still on login page. Sending Enter key to password field to force submit...")
            try:
                page.focus(password_field)
                page.press(password_field, "Enter")
            except Exception as e:
                log.warning(f"Failed to send Enter key: {e}")

        log.info("Waiting for post-submit navigation...")
        try:
            page.wait_for_url(lambda url: "accounts/login" not in url, timeout=15000)
            log.info(f"Navigated away from login page. New URL: {page.url}")
        except Exception as e:
            log.warning(f"Timed out waiting for URL change: {e}. Current URL: {page.url}")

    def _explain_login_problem(self, page, shot):
        """Say in the log what Instagram has against this login."""
        if "challenge" in page.url:
            log.error("SECURITY CHALLENGE/CHECKPOINT DETECTED! Instagram is requesting verification.")
            log.warning(f"Please check screenshot: {shot}")
        if "accounts/login" in page.url:
            log.error("Still on login page. Checking for visible error messages...")
            for sel in ["#loginForm p[role='alert']", "[role='alert']", "text='incorrect'"]:
                try:
                    alert = page.locator(sel).first
                    if alert.is_visible(timeout=2000):
                        log.warning(f"Alert found on page: {alert.text_content()}")
                except Exception as e:
                    log.debug(f"No message in {sel}: {e}")

    def _dismiss_login_dialogs(self, page):
        """ "Save login info?" and "Turn on notifications" """
        for text in ["Not now", "Not Now", "Skip", "Later", "Cancel"]:
            try:
                btn = page.locator(f"text='{text}'").last
                if btn.is_visible(timeout=2000):
                    btn.click(force=True)
                    time.sleep(1)
            except Exception as e:
                log.debug(f"Dialog button {text!r}: {e}")

    def connect(self) -> bool:
        """Verify credentials. Browser is opened on-demand for actions."""
        if self.username and self.password:
            self.logged_in = True
            log.info("Connected (lazy/on-demand browser enabled).")
            return True
        log.warning("Connection failed: missing credentials.")
        return False

    def _execute_with_browser(self, func, *args):
        """Helper to run a browser action with a temporary Playwright instance to save memory and CPU."""
        log.info("Launching on-demand Chromium browser...")
        t_start = time.time()
        
        # 1. Start browser
        if not self.start():
            return "Instagram browser start failed."
        
        # 2. Login or load cookies
        logged_in   = False
        login_check = self._is_logged_in(force_goto=True) if self._load_cookies() else False

        if login_check is True:
            logged_in = True
            self.logged_in = True
            log.info("✓ Restored session from cookies.")
        elif login_check is None:
            # Couldn't verify due to a transient error — the cookies might
            # still be perfectly good, so don't delete them or attempt a
            # fresh automated login (which Instagram is likely to challenge).
            log.warning("Could not verify session — leaving cookies in place, try again shortly.")
        elif time.time() - getattr(self, "_login_failed_at", 0) < 6 * 3600:
            # A password login failed lately: trying again every few minutes (the comment
            # replier runs often) only makes Instagram suspicious.
            log.warning("Logged out, and the last login attempt failed; not retrying yet.")
        else:
            log.info("Cookies expired or missing — doing fresh login.")
            try:
                os.remove(COOKIES_FILE)
            except FileNotFoundError:
                pass                    # there were none
            if self.login():
                logged_in = True
                self.logged_in = True
            else:
                self._login_failed_at = time.time()

        if not logged_in:
            self.stop()
            return ("Instagram login failed: Instagram logged BMO out. Import a fresh session with "
                    "bmo/tools/import_playwright_session.py.")

        # 3. Execute the function
        try:
            log.info(f"Executing browser action: {func.__name__}...")
            res = func(*args)
        except Exception as e:
            log.exception(f"Browser action failed: {e}")
            res = f"Instagram action failed: {e}"
        finally:
            # 4. Stop browser completely to free up 100% of memory and CPU!
            self.stop()
            log.info(f"Closed on-demand browser. Active time: {time.time()-t_start:.1f}s")

        return res

    # ── Steps that photos and reels share ─────────────────────────────────────
    def _close_popups(self, page):
        """ "Save your login info?", "Turn on notifications" """
        for text in ["Not now", "Not Now", "Cancel"]:
            try:
                page.locator(f"text='{text}'").last.click(timeout=2000, force=True)
                time.sleep(1)
            except Exception:
                pass                    # no such popup today

    def _click_create(self, page):
        """ "Create" in the left sidebar, then "Post" if it opens a menu."""
        create = page.get_by_text("Create", exact=True).first
        if not create.is_visible(timeout=3000):
            create = page.locator("svg[aria-label='New post'], svg[aria-label='New Post']").locator("..").first
        create.click(force=True)
        time.sleep(2)
        post = page.get_by_text("Post", exact=True).first
        if post.is_visible(timeout=2000):
            post.click(force=True)
            log.info("Selected 'Post' from Create submenu.")
            time.sleep(2)

    def _wait_until_shared(self, page, *messages, tries):
        """Instagram says when it's done; don't claim it before that."""
        for _ in range(tries):
            try:
                if any(page.get_by_text(m, exact=False).first.is_visible(timeout=500) for m in messages):
                    return True
            except Exception as e:
                log.debug(f"Looking for {messages[0]!r}: {e}")
            time.sleep(2)
        return False

    # ── Post photo to feed ────────────────────────────────────────────────────
    def post_photo(self, image_path: str, caption: str) -> str:
        return self._execute_with_browser(self._post_photo_impl, image_path, caption)

    def _post_photo_impl(self, image_path: str, caption: str, dry_run: bool = False) -> str:
        if not self.logged_in:
            return "Instagram browser not connected."
        if not os.path.exists(image_path):
            return f"Image not found: {image_path}"
        try:
            log.info(f"Posting photo using DESKTOP flow: {image_path}")
            
            # Create a dedicated Desktop context to bypass mobile PWA weirdness
            desktop_context = self._browser.new_context(
                viewport={"width": 1280, "height": 800},
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36",
                locale="en-US"
            )
            # Transfer auth cookies from the mobile context
            desktop_context.add_cookies(self._context.cookies())
            page = desktop_context.new_page()

            # Navigate home
            try:
                page.goto(self.IG_URL, timeout=15000)
                # networkidle often times out on Instagram due to constant polling, so we ignore timeouts here
                page.wait_for_load_state("networkidle", timeout=5000)
            except Exception as e:
                log.debug(f"Home page still busy: {e}")
            time.sleep(2)

            self._close_popups(page)
            try:
                self._click_create(page)
            except Exception as e:
                desktop_context.close()
                return f"Instagram post failed: Could not click Create button on desktop. {e}"

            # Upload the photo (The modal has a hidden input[type='file'])
            try:
                # Wait for the modal to fully render the file input
                file_input = page.locator("input[type='file']").first
                file_input.wait_for(state="attached", timeout=5000)
                file_input.set_input_files(image_path)
                log.info("Uploaded photo via Desktop UI.")
                time.sleep(3)
            except Exception as e:
                desktop_context.close()
                return f"Instagram post failed: Could not inject file into desktop modal. {e}"

            # Click Next twice (Bypass crop & filter screens)
            for step in ["crop", "filters"]:
                try:
                    page.get_by_role("button", name="Next").first.click()
                    time.sleep(2)
                except Exception as e:
                    log.warning(f"Desktop Next ({step}) button not found: {e}")

            # Add caption
            try:
                caption_box = page.locator(CAPTION_BOX).first
                caption_box.click()
                caption_box.fill(caption)
                caption_box.press("End")
                caption_box.type(" ")   # closes the hashtag suggestions the last tag opened
                log.info("Filled caption.")
                time.sleep(1)
            except Exception as e:
                log.warning(f"Caption error on desktop: {e}")

            if dry_run:   # stop before anything is published
                page.screenshot(path=os.path.join(_IG_TMP_DIR, "photo_dry_run.png"))
                share = page.get_by_role("button", name="Share").first
                visible = share.is_visible(timeout=3000)
                desktop_context.close()
                return f"dry run: ready to share (Share button visible: {visible})"

            # Click Share
            try:
                page.get_by_role("button", name="Share").first.click()
                log.info("Clicked Share button.")
            except Exception as e:
                desktop_context.close()
                return f"Instagram post failed: Could not click Share on desktop. {e}"

            shared = self._wait_until_shared(page, "Your post has been shared", "Post shared", tries=30)

            # Clean up
            self._context.add_cookies(desktop_context.cookies())
            self._save_cookies()
            desktop_context.close()

            if not shared:
                log.warning("Photo: no 'shared' message after a minute.")
                return "Instagram post may still be uploading. Check the app in a minute."
            log.info("✓ Photo posted via Desktop flow!")
            return "Instagram post published! ✓"

        except Exception as e:
            log.error(f"Post error: {e}")
            return f"Instagram post failed: {e}"

    # ── Post a reel (a video, through the desktop "Create" flow) ─────────────
    def post_reel(self, video_path: str, caption: str) -> str:
        self._need_video = True
        try:
            return self._execute_with_browser(self._post_reel_impl, video_path, caption)
        finally:
            self._need_video = False

    def _post_reel_impl(self, video_path: str, caption: str, dry_run: bool = False) -> str:
        """Instagram's web upload shares every video as a reel. Same steps as a photo,
        plus the "videos are now reels" notice and a longer wait while it uploads.
        dry_run stops before Share (to check the steps still match Instagram's page).
        A failed step leaves a screenshot in ig_tmp/reel_failed.png."""
        page = None

        def failed(msg):
            try:
                page.screenshot(path=os.path.join(_IG_TMP_DIR, "reel_failed.png"))
            except Exception as e:
                log.debug(f"No screenshot of it: {e}")
            log.info(f"Reel: {msg}")
            return f"Instagram reel failed: {msg}"
        if not self.logged_in:
            return "Instagram browser not connected."
        if not os.path.exists(video_path):
            return f"Video not found: {video_path}"
        ctx = self._browser.new_context(
            viewport={"width": 1280, "height": 800},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/114.0.0.0 Safari/537.36",
            locale="en-US")
        try:
            ctx.add_cookies(self._context.cookies())
            page = ctx.new_page()
            log.info(f"Posting reel: {video_path}")
            try:
                page.goto(self.IG_URL, timeout=20000)
                page.wait_for_load_state("networkidle", timeout=5000)
            except Exception as e:
                log.debug(f"Home page still busy: {e}")
            time.sleep(2)
            self._close_popups(page)
            try:
                self._click_create(page)
            except Exception as e:
                return failed(f"could not open Create. {e}")

            try:
                file_input = page.locator("input[type='file']").first
                file_input.wait_for(state="attached", timeout=8000)
                file_input.set_input_files(video_path)
                log.info("Video chosen.")
                time.sleep(5)
            except Exception as e:
                return failed(f"could not choose the video. {e}")

            # "Video posts are now shared as reels" -> OK
            try:
                page.get_by_role("button", name="OK").first.click(timeout=4000)
                time.sleep(1)
            except Exception:
                pass                    # it doesn't always ask

            # Crop -> Edit (cover, trim) -> caption
            for step in ("crop", "edit"):
                try:
                    page.get_by_role("button", name="Next").first.click(timeout=15000)
                    time.sleep(3)
                except Exception as e:
                    log.warning(f"Reel: no Next on the {step} step: {e}")

            try:
                box = page.locator(CAPTION_BOX).first
                box.click(timeout=8000)
                box.fill(caption)
                box.press("End")
                box.type(" ")      # closes the hashtag suggestions the last tag opened
                time.sleep(1)
                log.info(f"Reel caption filled ({len(box.inner_text())} chars).")
            except Exception as e:
                log.warning(f"Reel caption error: {e}")

            if dry_run:
                page.screenshot(path=os.path.join(_IG_TMP_DIR, "reel_dry_run.png"))
                share = page.get_by_role("button", name="Share").first
                return f"dry run: ready to share (Share button visible: {share.is_visible(timeout=3000)})"
            try:
                page.get_by_role("button", name="Share").first.click(timeout=8000)
                log.info("Reel: clicked Share, uploading...")
            except Exception as e:
                return failed(f"could not click Share. {e}")

            # Uploading a video takes a while; Instagram says when it's done.
            done = self._wait_until_shared(page, "Your reel has been shared", "Reel shared", tries=60)
            self._context.add_cookies(ctx.cookies())
            self._save_cookies()
            if done:
                log.info("✓ Reel posted!")
                return "Instagram reel published! ✓"
            failed("no 'shared' message after 2 minutes")
            return "Instagram reel may still be uploading. Check the app in a minute."
        except Exception as e:
            return failed(str(e))
        finally:
            try:
                ctx.close()
            except Exception as e:
                log.debug(f"Closing the page: {e}")

    # ── Post story ────────────────────────────────────────────────────────────
    def post_story(self, image_path: str) -> str:
        return self._execute_with_browser(self._post_story_impl, image_path)

    def _post_story_impl(self, image_path: str) -> str:
        if not self.logged_in:
            return "Instagram browser not connected."
        if not os.path.exists(image_path):
            return f"Image not found: {image_path}"
        try:
            log.info(f"Posting story: {image_path}")
            story = StoryUpload(self._page, image_path)
            story.open(self.IG_URL)
            if not story.choose_picture():
                return "Instagram story failed: Could not upload file."
            shared = story.share()
            self._save_cookies()
            if not shared:
                return "Instagram story: I couldn't find the share button, so it's probably not up. Check the app."
            log.info("✓ Story posted!")
            return "Instagram story posted! ✓"
        except Exception as e:
            log.error(f"Story error: {e}")
            return f"Instagram story failed: {e}"

    def get_followers(self) -> str:
        return self._execute_with_browser(self._get_followers_impl)

    def _get_followers_impl(self) -> str:
        try:
            page = self._page
            page.goto(f"{self.IG_URL}/{self.username}/", timeout=15000)
            page.wait_for_load_state("networkidle", timeout=10000)
            # Extract from meta or page content
            el = page.locator("meta[name='description']").get_attribute("content")
            if el:
                import re
                m = re.search(r"([\d,]+)\s+Followers", el)
                if m:
                    return m.group(1)
        except Exception as e:
            log.warning(f"Couldn't read the number of followers: {e}")
        return "N/A"
