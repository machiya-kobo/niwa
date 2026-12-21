"""The blog on the garden's own pages, for the owner only: read-only, from what Niwa already reads (blog.py).

The owner's Stream shows the blog's live and held posts (stream.py), each linked by post_link: a live post to the public
blog (NIWA_BLOG_PUBLIC_URL), else to its preview (NIWA_BLOG_PREVIEW_URL). Never shown on the public garden, Gemini,
Gopher or the feed: only niwa.py's owner routes ask for it.
"""
import subprocess

import blog as blog_mod

SHOWN = ("live", "held")        # the Stream's two kinds of blog entry


def post_link(post, public="", preview=""):
    """Where a post's links go: a live post to NIWA_BLOG_PUBLIC_URL + its URL, else to its preview; a post that isn't
    live yet only to its preview (the public blog doesn't have it). "" when neither is set."""
    if post.state == "live" and public:
        return public + post.url
    return preview + post.url if preview else ""


def posts_of(blog):
    """The blog's posts, or [] when the clone can't be read: a broken blog never takes a garden page down."""
    if blog is None:
        return []
    try:
        return blog.posts()
    except (blog_mod.BlogError, OSError, subprocess.SubprocessError, ValueError) as err:
        print("niwa: blog: %s" % str(err)[:200], flush=True)
        return []
