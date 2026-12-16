"""One renderer for photo text and its live preview."""

import nh3
from markdown_it import MarkdownIt
from markupsafe import Markup

# Parse image syntax so the sanitizer can drop it as a unit, including the URL.
_parser = MarkdownIt("commonmark", {"html": False}).disable(["heading", "lheading"])
_cleaner = nh3.Cleaner(
    tags={"p", "br", "em", "strong", "a", "ul", "ol", "li", "blockquote", "code", "pre", "hr"},
    attributes={"a": {"href", "title"}},
    url_schemes={"http", "https"},
    url_relative="deny",
)


def render_markdown(text: str) -> Markup:
    return Markup(_cleaner.clean(_parser.render(text)))  # noqa: S704
