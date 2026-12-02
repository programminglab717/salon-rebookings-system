"""Download the pinned Node.js tarball, verify its SHA-256, unpack it into /usr/local (strip 1 component).

Used by the Dockerfile instead of apt + curl + xz, so the image has no unpinned OS packages.
usage: python install_node.py <version> <arch: x64|arm64> <sha256>
"""

import hashlib
import io
import sys
import tarfile
import urllib.request

version, arch, sha = sys.argv[1:4]
url = f"https://nodejs.org/dist/v{version}/node-v{version}-linux-{arch}.tar.xz"
data = urllib.request.urlopen(url, timeout=300).read()
got = hashlib.sha256(data).hexdigest()
if got != sha:
    sys.exit(f"node checksum mismatch: expected {sha}, got {got}")
skip = {"CHANGELOG.md", "LICENSE", "README.md"}
with tarfile.open(fileobj=io.BytesIO(data), mode="r:xz") as tar:
    members = []
    for m in tar.getmembers():
        parts = m.name.split("/", 1)
        if len(parts) < 2 or not parts[1] or parts[1] in skip:
            continue
        m.name = parts[1]
        if m.islnk():
            m.linkname = m.linkname.split("/", 1)[-1]
        members.append(m)
    tar.extractall("/usr/local", members=members, filter="data")
print(f"node {version} ({arch}) installed")
