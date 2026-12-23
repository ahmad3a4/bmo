"""
Posting a story through Instagram's mobile page. Instagram changes that page often, so
every step knows several ways and goes on to the next when one doesn't work.

    story = StoryUpload(page, "card.jpg")
    story.open("https://www.instagram.com")
    if story.choose_picture():
        shared = story.share()
"""
import os
import time

from bmo.instagram import page_js
from bmo.log import get_log
from bmo.paths import IG_TMP_DIR

log = get_log("INSTAGRAM-WEB")

PLUS_BUTTONS = ("svg[aria-label='New post']", "svg[aria-label='New Post']", "svg[aria-label='Create']",
                "[aria-label='New post']", "[aria-label='New Post']", "[aria-label='Create']")
SHARE_BUTTONS = ("Your story", "Your Story", "Share", "Share to story", "Share to Story", "Share to")


class StoryUpload:
    def __init__(self, page, image_path):
        self.page, self.image, self.uploaded = page, image_path, False

    # ── 1. The home page, without popups ─────────────────────────────────────
    def open(self, url):
        page = self.page
        page.goto(url, timeout=15000)
        page.wait_for_load_state("networkidle", timeout=10000)
        time.sleep(2)
        for label in ["Not now", "Cancel", "Skip", "Close"]:
            try:
                page.locator(f"text='{label}'").last.click(timeout=2000, force=True)
                log.info(f"Dismissed popup: {label}")
                time.sleep(1)
            except Exception:
                pass                    # no such popup today
        try:
            page.evaluate(page_js.CLOSE_POPUPS)
            time.sleep(1)
        except Exception as e:
            log.debug(f"Sweeping popups away: {e}")
        # Whichever button opens a "choose a file" window: answer it with the picture.
        page.on("filechooser", self._answer_file_chooser)

    def _answer_file_chooser(self, chooser):
        try:
            chooser.set_files(self.image)
            self.uploaded = True
            log.info("Answered the file chooser with the picture.")
        except Exception as e:
            log.warning(f"Error setting files on intercepted chooser: {e}")

    # ── 2. The picture ───────────────────────────────────────────────────────
    def choose_picture(self):
        """Hand over the picture. Returns whether that worked."""
        for way in (self._through_a_file_input, self._through_the_bubble, self._through_the_menu,
                    self._through_the_last_input, self._through_the_first_input):
            way()
            if self.uploaded:
                return True
        return False

    def _through_a_file_input(self):
        """Straight into the page's own file inputs, without a click: the likeliest first."""
        page = self.page
        try:
            log.info("Analyzing DOM file inputs for direct injection...")
            inputs = page.evaluate(page_js.FILE_INPUTS)
            log.info(f"Found DOM file inputs: {inputs}")
            likely = [i["index"] for i in inputs if i["type"] == "story"]
            likely += [i["index"] for i in inputs if i["top"] < 250 and i["index"] not in likely]
            likely += [i["index"] for i in inputs if i["index"] not in likely]
        except Exception as e:
            log.warning(f"DOM file input analysis failed: {e}")
            return
        for idx in likely:
            try:
                log.info(f"Trying direct injection on input index {idx}...")
                page.locator("input[type='file']").nth(idx).set_input_files(self.image)
                time.sleep(4)
                if page.evaluate(page_js.COMPOSER_IS_OPEN):
                    log.info(f"Direct injection on input index {idx} succeeded! Story composer loaded.")
                    self.uploaded = True
                    return
            except Exception as e:
                log.warning(f"Direct injection on input index {idx} failed: {e}")

    def _through_the_bubble(self):
        """Tap the "Your story" bubble at the top."""
        try:
            log.info("Direct injection didn't trigger composer. Clicking 'Your story' bubble...")
            bubble = self.page.locator("text='Your story'").first
            if bubble.is_visible(timeout=3000):
                bubble.click(force=True, timeout=3000)
                self._wait_for_chooser("Direct bubble click upload succeeded!")
        except Exception as e:
            log.warning(f"Bubble click upload failed/bypassed: {e}")

    def _through_the_menu(self):
        """The '+' button, then "Story"."""
        if not (self._click_plus() or self._click_plus_by_script("'+' button", page_js.CLICK_PLUS)):
            self._click_plus_by_script("bottom bar", page_js.CLICK_MIDDLE_OF_BOTTOM_BAR)
        time.sleep(2)                   # for the menu to open
        try:
            log.info("Clicking 'Story' option in popup...")
            self.page.locator("text='Story'").last.click(force=True, timeout=3000)
            self._wait_for_chooser("Story menu click upload succeeded!")
        except Exception as e:
            log.warning(f"'Story' menu click failed: {e}")

    def _click_plus(self):
        for sel in PLUS_BUTTONS:
            try:
                icon = self.page.locator(sel).first
                button = icon.locator("xpath=./ancestor::button[1] | ./ancestor::div[@role='button'][1] | .").first
                if button.count() > 0 and button.is_visible():
                    log.info(f"Clicking '+' icon button natively with selector: {sel}")
                    button.click(force=True, timeout=3000)
                    return True
            except Exception as e:
                log.debug(f"'+' as {sel}: {e}")
        return False

    def _click_plus_by_script(self, what, script):
        log.info(f"Trying a script to click the {what}...")
        try:
            clicked = self.page.evaluate(script)
            if clicked:
                log.info(f"Clicked the {what} by script: {clicked}")
            return bool(clicked)
        except Exception as e:
            log.warning(f"Clicking the {what} by script failed: {e}")
            return False

    def _wait_for_chooser(self, done):
        for _ in range(10):
            if self.uploaded:
                break
            time.sleep(0.5)
        if self.uploaded:
            log.info(done)
            time.sleep(3)

    def _through_the_last_input(self):
        try:
            self.page.locator("input[type='file']").last.set_input_files(self.image)
            log.info("Fallback direct injection into last input succeeded.")
            self.uploaded = True
            time.sleep(3)
        except Exception as e:
            log.debug(f"The last file input: {e}")

    def _through_the_first_input(self):
        try:
            self.page.locator("input[type='file']").first.set_input_files(self.image)
            log.info("Fallback direct injection into first input succeeded.")
            self.uploaded = True
            time.sleep(3)
        except Exception as e:
            shot = os.path.join(IG_TMP_DIR, "ig_create_debug.png")
            self.page.screenshot(path=shot)
            log.warning(f"Direct story file upload fallback failed: {e}. See {shot}")

    # ── 3. Share it ──────────────────────────────────────────────────────────
    def share(self):
        """Go through the screens after the picture. Returns whether a share button was found."""
        self._next_screens()
        log.info("Waiting for story preview to render...")
        time.sleep(8)
        shared = self._click_share() or self._click_share_by_script()
        if not shared:
            dump = os.path.join(IG_TMP_DIR, "ig_share_debug.html")
            with open(dump, "w", encoding="utf-8") as f:
                f.write(self.page.content())
            log.warning(f"Could not find final share button. See {dump}")
            self.page.keyboard.press("Enter")
        time.sleep(5)
        return shared

    def _next_screens(self):
        """The "Story" tab if there is one, then "Next" through crop and filters."""
        try:
            tab = self.page.locator("button:has-text('Story')").first
            if tab.is_visible(timeout=3000):
                tab.click()
                time.sleep(1)
        except Exception as e:
            log.debug(f"No Story tab: {e}")
        for _ in range(3):
            try:
                button = self.page.locator("button:has-text('Next')").first
                if button.is_visible(timeout=3000):
                    button.click()
                    time.sleep(2)
            except Exception as e:
                log.debug(f"No more Next: {e}")
                break

    def _click_share(self):
        for label in SHARE_BUTTONS:
            try:
                button = self.page.locator(f"text='{label}'").last
                if button.is_visible(timeout=2000):
                    log.info(f"Found final share button natively: '{label}'. Clicking...")
                    button.click(force=True)
                    return True
            except Exception as e:
                log.warning(f"Direct Python share click failed for '{label}': {e}")
        return False

    def _click_share_by_script(self):
        log.info("Native share buttons not visible/clickable. Proceeding to JS-based solver...")
        for _ in range(8):
            try:
                clicked = self.page.evaluate(page_js.CLICK_SHARE)
                if clicked:
                    log.info(f"Clicked share button: '{clicked}'")
                    return True
            except Exception as e:
                log.warning(f"Share button click attempt failed: {e}")
            time.sleep(2)
        return False
