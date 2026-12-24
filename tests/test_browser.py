"""What only a browser can show: a Publish that finds something says so on the first screen, and the buttons that need the
server when there is none. Niwa runs as its own process on the sample vault with two invented notes, so a test can stop
and start it, which is how the connection "drops".

Needs Playwright for Python with Chromium and WebKit (as tools/screenshots does); without it, or without an engine, its
tests are skipped.
"""
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

try:
    from playwright.sync_api import Error as BrowserError, sync_playwright
except ImportError:
    sync_playwright = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PHONE = {"width": 393, "height": 852}
LINES = "Two cores, one switch, and a grommet where the flex meets the frame.\n\n" * 30
NOTES = {
    "Lamp wiring.md": "---\ntitle: Lamp wiring\n---\n" + LINES + "Spare parts: maker@example.org.\n",
    "Shade sizes.md": "---\ntitle: Shade sizes\npublish: true\n---\nSee [[Washi paper]].\n",
}
SHADE, WASHI = "/n/Notes/Shade%20sizes", "/n/Notes/Washi%20paper"
NEEDS = "Needs a connection"
GONE = "The pages kept on this device are gone."
UNSURE = "Niwa didn't answer, so you may still be signed in. Try again when you're back online."
# as with NIWA_AUTH=nogon, which needs a sign-in service: the Rooms menu has a Sign Out row
SERVE = "import sys; sys.path.insert(0, sys.argv[1]); import niwa; niwa.shell.SIGNIN = True; niwa.main()"


class Niwa:
    """Niwa on a copy of the sample vault, open to this machine only."""

    def __init__(self):
        self.work = tempfile.mkdtemp()
        vault = os.path.join(self.work, "vault")
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="Demo",
                   GIT_AUTHOR_EMAIL="demo@example.invalid", GIT_COMMITTER_NAME="Demo", GIT_COMMITTER_EMAIL="demo@example.invalid")
        subprocess.run([os.path.join(ROOT, "tools", "demo-vault"), vault], check=True, capture_output=True, env=env)
        for name, text in NOTES.items():
            with open(os.path.join(vault, "personal", "Notes", name), "w") as f:
                f.write(text)
        subprocess.run(["git", "add", "-A"], cwd=vault, check=True, env=env)
        subprocess.run(["git", "commit", "-q", "-m", "notes"], cwd=vault, check=True, env=env)
        subprocess.run(["git", "clone", "-q", "--bare", vault, vault + ".git"], check=True, env=env)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.base = "http://127.0.0.1:%d" % port
        env = {k: v for k, v in env.items() if not k.startswith(("NIWA_", "MACHIYA_"))}
        self.env = dict(env, NIWA_REPO_URL="file://%s.git" % vault, NIWA_REPO_DIR=os.path.join(self.work, "clone"),
                        NIWA_REPO_SUBDIR="personal", NIWA_DB=os.path.join(self.work, "data", "niwa.sqlite3"), NIWA_AUTH="open",
                        NIWA_BIND="127.0.0.1", NIWA_PORT=str(port), NIWA_ARCHIVE="none")
        self.server = None
        self.start()

    def start(self):
        self.server = subprocess.Popen([sys.executable, "-c", SERVE, os.path.join(ROOT, "app")], env=self.env,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(150):
            try:
                with urllib.request.urlopen(self.base + SHADE, timeout=5):
                    return
            except OSError:
                time.sleep(.2)
        raise RuntimeError("niwa didn't start")

    def stop(self):
        if self.server:
            self.server.send_signal(signal.SIGTERM)
            try:
                self.server.wait(10)
            except subprocess.TimeoutExpired:
                self.server.kill()
                self.server.wait()
        self.server = None


class Browser:
    ENGINE = ""

    @classmethod
    def setUpClass(cls):
        if sync_playwright is None:
            raise unittest.SkipTest("needs Playwright")
        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)
        try:
            cls.browser = getattr(cls.playwright, cls.ENGINE).launch()
        except BrowserError as err:
            raise unittest.SkipTest("no %s: %s" % (cls.ENGINE, str(err).splitlines()[0]))
        cls.addClassCleanup(cls.browser.close)
        cls.niwa = Niwa()
        cls.addClassCleanup(shutil.rmtree, cls.niwa.work, True)
        cls.addClassCleanup(cls.niwa.stop)

    def setUp(self):
        if not self.niwa.server:
            self.niwa.start()
        context = self.browser.new_context(viewport=PHONE)
        context.set_default_timeout(10000)
        self.addCleanup(context.close)
        self.page = context.new_page()

    def open(self, path):
        """The page, served through Niwa's service worker, as in the installed app."""
        self.page.goto(self.niwa.base + path)
        self.page.evaluate("navigator.serviceWorker.ready.then(() => navigator.serviceWorker.controller || "
                           "new Promise((ok) => navigator.serviceWorker.addEventListener('controllerchange', ok)))")
        self.page.goto(self.niwa.base + path)

    def on_screen(self, el):
        box = el.bounding_box()
        return bool(box) and box["y"] >= 0 and box["y"] + box["height"] <= PHONE["height"]

    def test_publish_with_a_warning_says_so_on_the_first_screen(self):
        self.open("/queue")
        self.page.locator("li.qrow", has_text="Lamp wiring").get_by_role("button", name="Publish").click()
        self.page.wait_for_url("**/publish")
        self.assertTrue(self.on_screen(self.page.get_by_text("Not published yet: 1 warning").first))
        go = self.page.get_by_role("button", name="Publish with 1 warning")
        self.assertEqual(go.count(), 1)
        self.assertTrue(self.on_screen(go))
        self.assertTrue(self.on_screen(self.page.locator("ul.checks mark", has_text="maker@example.org")))
        go.click()
        self.page.wait_for_url("**/n/Notes/Lamp%20wiring")
        self.page.get_by_role("button", name="Unpublish").click()              # as it was, for the other tests
        go.wait_for()

    def test_a_saved_copys_buttons_are_off_until_the_page_is_fresh(self):
        self.open(WASHI)
        self.open(SHADE)
        self.niwa.stop()
        self.page.reload()
        self.assertIsNotNone(self.page.get_attribute("body", "data-offline"))
        posts = self.page.locator('form[method="post"]:not(.signout) button')
        self.assertGreaterEqual(posts.count(), 2)                              # Save and Unpublish
        for i in range(posts.count()):
            self.assertTrue(posts.nth(i).is_disabled(), posts.nth(i).inner_text())
        for form in self.page.locator('form[method="post"]:not(.signout)').all():
            self.assertIn(NEEDS, form.inner_text())
        # one that joins the page later (the results put away) is off too
        self.page.evaluate("document.querySelector('main').insertAdjacentHTML('beforeend', "
                           "'<form id=late method=post action=/x><button>Late</button></form>')")
        self.page.wait_for_selector("#late button:disabled")
        self.assertTrue(self.page.locator("form.searchbar input").is_enabled())
        self.page.locator(".nbody a", has_text="Washi paper").click()          # a kept note still opens
        self.page.wait_for_url("**" + WASHI)
        self.assertEqual(self.page.locator("article.note h1").inner_text(), "Washi paper")
        self.page.goto(self.niwa.base + SHADE)
        self.niwa.start()
        self.page.get_by_role("link", name="Try Again").click()
        self.page.wait_for_selector("body:not([data-offline])")
        self.page.wait_for_load_state()
        self.assertTrue(self.page.get_by_role("button", name="Unpublish").is_enabled())
        self.assertNotIn(NEEDS, self.page.locator("main").inner_text())

    def test_a_page_with_nobody_to_tell_shows_the_offline_page(self):
        self.open(SHADE)
        self.niwa.stop()
        self.page.evaluate("document.querySelector('.metaform').submit()")            # no submit event: the page isn't asked
        self.page.get_by_role("heading", name="Offline").wait_for()
        self.assertTrue(self.page.get_by_role("link", name="Open the Garden").is_visible())

    def test_a_press_when_the_connection_drops_keeps_the_page_and_whats_typed(self):
        self.open(SHADE)
        self.page.select_option("select[name=growth]", "evergreen")
        self.page.evaluate("document.querySelector('.metaform').insertAdjacentHTML('beforeend', '<input name=typed>')")
        self.page.fill("input[name=typed]", "half a sentence")
        self.niwa.stop()
        save = self.page.get_by_role("button", name="Save")
        for _ in range(2):                                                     # a second try too
            save.click(no_wait_after=True)
            self.page.locator(".metaform .needs", has_text=NEEDS).wait_for()
            self.page.evaluate("document.querySelector('.needs').remove()")
        self.assertEqual(self.page.url, self.niwa.base + SHADE)
        self.assertEqual(self.page.input_value("select[name=growth]"), "evergreen")
        self.assertEqual(self.page.input_value("input[name=typed]"), "half a sentence")
        self.assertTrue(save.is_enabled())                                     # to press again
        self.niwa.start()
        with self.page.expect_navigation():
            save.click()                                                       # and then it arrives, whole
        self.assertEqual(self.page.url, self.niwa.base + SHADE)
        self.assertEqual(self.page.locator(".nmeta .stage").inner_text(), "Evergreen")

    def kept(self):
        """How many pages and files the service worker keeps on this device."""
        return self.page.evaluate("""async () => {
            let n = 0;
            for (const name of ["notes-v1", "pages-v1", "assets-v1"])
                if (await caches.has(name)) n += (await (await caches.open(name)).keys()).length;
            return n;
        }""")

    def sign_out(self):
        self.page.locator(".tabbar summary", has_text="Rooms").click()
        self.page.locator(".tabbar").get_by_role("button", name="Sign Out").click(no_wait_after=True)

    def test_sign_out_on_a_saved_copy_clears_what_this_device_keeps(self):
        self.open(WASHI)
        self.open(SHADE)
        self.niwa.stop()
        self.page.reload()
        self.assertIsNotNone(self.page.get_attribute("body", "data-offline"))
        self.assertGreaterEqual(self.kept(), 2)
        self.sign_out()
        self.page.locator(".banner", has_text=GONE + " " + UNSURE).wait_for()
        self.assertEqual(self.kept(), 0)
        self.assertEqual(self.page.url, self.niwa.base + SHADE)
        for path in (SHADE, WASHI):                                            # neither can be read here any more
            self.page.goto(self.niwa.base + path)
            self.page.get_by_role("heading", name="Offline").wait_for()

    def test_sign_out_when_the_connection_drops_clears_them_too(self):
        self.open(SHADE)
        self.niwa.stop()
        self.assertGreaterEqual(self.kept(), 1)
        self.sign_out()
        self.page.locator(".banner", has_text=GONE + " " + UNSURE).wait_for()
        self.assertEqual(self.kept(), 0)
        self.assertEqual(self.page.url, self.niwa.base + SHADE)
        # kept again by another tab, say: the next press clears again
        self.page.evaluate("caches.open('notes-v1').then((c) => c.put('/n/x', new Response('x')))")
        self.assertEqual(self.kept(), 1)
        self.page.evaluate("document.querySelector('.banner').remove()")
        self.sign_out()
        self.page.locator(".banner", has_text=GONE).wait_for()
        self.assertEqual(self.kept(), 0)
        self.niwa.start()
        self.sign_out()                                                        # and then it reaches the server
        self.page.wait_for_url("**/signout")

    def test_sign_out_doesnt_say_theyre_gone_when_they_arent(self):
        self.open(SHADE)
        self.niwa.stop()
        self.page.evaluate("""() => {                                          // the worker never hears of it
            const send = ServiceWorker.prototype.postMessage;
            ServiceWorker.prototype.postMessage = function (msg, ...rest) {
                if (msg.type !== "CLEAR_OFFLINE") send.call(this, msg, ...rest);
            };
        }""")
        self.sign_out()
        self.page.locator(".banner", has_text=NEEDS + ". " + UNSURE).wait_for()
        self.assertGreaterEqual(self.kept(), 1)
        self.assertEqual(self.page.get_by_text(GONE).count(), 0)


class ChromiumTest(Browser, unittest.TestCase):
    ENGINE = "chromium"


class WebKitTest(Browser, unittest.TestCase):
    ENGINE = "webkit"


if __name__ == "__main__":
    unittest.main()
