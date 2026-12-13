import unittest

from util import load

jlc = load("jlcpcb-parts-search", "jlcpcb")


class HtmlRedirect(unittest.TestCase):
    def test_lcsc_script_redirect(self):
        html = ("<script>window.top.location.href='https://datasheet.lcsc.com/datasheet/pdf/"
                "747a.pdf?productCode=C5373240'</script>")
        self.assertEqual(jlc.html_redirect(html),
                         "https://datasheet.lcsc.com/datasheet/pdf/747a.pdf?productCode=C5373240")

    def test_other_host_refused(self):
        self.assertIsNone(jlc.html_redirect("<script>location.href='https://evil.example/x.pdf'</script>"))
        self.assertIsNone(jlc.html_redirect("<script>location.href='https://lcsc.com.evil.example/x'</script>"))

    def test_plain_http_refused(self):
        self.assertIsNone(jlc.html_redirect("<script>location='http://datasheet.lcsc.com/x.pdf'</script>"))

    def test_no_redirect(self):
        self.assertIsNone(jlc.html_redirect("<html><body>viewer</body></html>"))


if __name__ == "__main__":
    unittest.main()
