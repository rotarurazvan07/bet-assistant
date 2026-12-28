"""Small parse helpers shared by scrape-kit v0.4.0 finders."""


def desc_text(el) -> str:
    """Return the concatenated descendant text of a scrapling Selector.

    Joins every text node beneath ``el`` with single spaces, then collapses
    whitespace so callers get straightforward comparable text. Returns an
    empty string when the element is ``None`` or has no text.
    """
    if el is None:
        return ""
    return " ".join(el.css("::text").getall()).strip()


def first_or_none(selectors):
    """Return the first matched Selector, or ``None`` when there are no matches.

    ``Selectors.first()`` wraps a missing match in a truthy ``Selector`` whose
    underlying selector is ``None``, so ``sel.css(...).first() is None`` is
    never True. Guard on the container's emptiness instead.
    """
    if not selectors:
        return None
    return selectors.first()
