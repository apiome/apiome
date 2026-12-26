"""Where this build came from.

``install.sh`` rewrites this file before building when it installs something other than a
``cli-v*`` release tag, so that ``apiome --version`` can tell two such builds apart.
"""

#: The full commit hash of a non-release install; empty for a release or a source checkout.
COMMIT = ""
