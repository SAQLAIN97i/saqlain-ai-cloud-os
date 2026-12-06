import unittest
from unittest.mock import patch

from src.browser.controller import BrowserController, BrowserPolicy


class FakeBrowser:
    def __init__(self):
        self.current_url = "https://example.com/"
        self.page_text = "Example page text"
        self.clicked = []
        self.filled = []

    def navigate(self, url):
        self.current_url = url

    def read_page(self, max_chars):
        return self.page_text[:max_chars]

    def click(self, selector):
        self.clicked.append(selector)

    def fill(self, selector, value):
        self.filled.append((selector, value))


class BrowserControllerTests(unittest.TestCase):
    def test_blocks_non_https_credentials_and_nonstandard_ports(self):
        policy = BrowserPolicy()
        for url in ("http://example.com", "file:///etc/passwd",
                    "https://user:pass@example.com", "https://example.com:8443"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                policy.validate_url(url)

    def test_blocks_private_and_local_destinations(self):
        policy = BrowserPolicy()
        for url in ("https://127.0.0.1", "https://10.0.0.2",
                    "https://localhost", "https://router.local"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                policy.validate_url(url)

    @patch("src.browser.controller.socket.getaddrinfo")
    def test_rejects_hostname_resolving_to_private_ip(self, resolve):
        resolve.return_value = [(None, None, None, None, ("192.168.1.2", 443))]
        with self.assertRaises(ValueError):
            BrowserPolicy().validate_url("https://internal.example")

    @patch("src.browser.controller.socket.getaddrinfo")
    def test_domain_allowlist_and_public_host(self, resolve):
        resolve.return_value = [(None, None, None, None, ("93.184.216.34", 443))]
        policy = BrowserPolicy(allowed_domains=("example.com",))
        self.assertEqual(policy.validate_url("https://docs.example.com/a"), "https://docs.example.com/a")
        with self.assertRaises(ValueError):
            policy.validate_url("https://not-example.org")

    def test_navigation_read_click_fill(self):
        browser = FakeBrowser()
        controller = BrowserController(browser, BrowserPolicy())
        self.assertEqual(controller.navigate("https://example.com"), {"url": "https://example.com"})
        self.assertEqual(controller.read_page(7)["text"], "Example")
        controller.click("button.submit")
        controller.fill("#search", "query")
        self.assertEqual(browser.clicked, ["button.submit"])
        self.assertEqual(browser.filled, [("#search", "query")])

    def test_revalidates_after_navigation_and_click_redirects(self):
        browser = FakeBrowser()
        controller = BrowserController(browser)
        browser.navigate = lambda url: setattr(browser, "current_url", "https://127.0.0.1/")
        with self.assertRaises(ValueError):
            controller.navigate("https://example.com")
        browser.current_url = "https://example.com/"
        browser.click = lambda selector: setattr(browser, "current_url", "https://localhost/")
        with self.assertRaises(ValueError):
            controller.click("a.next")

    def test_bounds_selector_input_and_page_text(self):
        controller = BrowserController(FakeBrowser())
        with self.assertRaises(ValueError):
            controller.click(" ")
        with self.assertRaises(ValueError):
            controller.fill("#field", "x" * 4001)
        with self.assertRaises(ValueError):
            controller.read_page(20001)


if __name__ == "__main__":
    unittest.main()
