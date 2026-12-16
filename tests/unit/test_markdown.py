from app.markdown import render_markdown


def test_safe_markdown() -> None:
    html = render_markdown(
        "**Hello** <script>alert(1)</script> <b>raw</b> "
        "[bad](javascript:alert(1)) [file](file:///private) "
        "![image](https://example.org/tracker) [archive](https://example.org)"
    )
    assert "<strong>Hello</strong>" in html
    assert "<script" not in html and "<b>" not in html
    assert "<img" not in html and html.count("href=") == 1
    assert 'href="https://example.org"' in html
