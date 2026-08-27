"""Request-path predicates shared by the app and its middleware.

`main.py` owns the SPA catch-all and `middleware/security_headers.py` owns response
headers, and both have to answer the same question: is this path an API route? The
middleware cannot import `main` (main imports the middleware), so the predicate lives
here rather than in either of them.
"""


def is_api_path(requested: str) -> bool:
    """Whether a path is an API route.

    Leading slashes are stripped and the comparison is case-insensitive so `//api/x`
    and `/API/x` cannot slip past the guard — for the catch-all that means getting
    answered with the SPA shell, and for the header middleware it would mean an
    authenticated JSON body going out cacheable.
    """
    normalized = requested.lstrip("/").lower()
    return normalized == "api" or normalized.startswith("api/")
