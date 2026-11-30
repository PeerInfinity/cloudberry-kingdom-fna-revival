#!/usr/bin/env python3
"""wasm_patches.py: keep cloudberry-kingdom-wasm as a patch set against Pwnee's original repository.

PeerInfinity/cloudberry-kingdom-wasm starts with an unmodified import of PwneeStudios/Cloudberry-Kingdom
(its root commit, the engine-only subset) and builds everything else on top. This tool turns
"root commit -> head" into patches/wasm/ in this repository, and turns patches/wasm/ plus your own copy of
Pwnee's repository back into the wasm repository's tree. Only the diffs, the files that are original to the wasm
repository, and a list of Pwnee paths with their git blob hashes are stored here: no file of Pwnee's ever is whole.

  export  <wasm-repo> --pwnee CLONE [--ref REF] [--allow-copied PATH]...
          Rewrites patches/wasm/ from the wasm repository at REF (default origin/main).
  apply   <pwnee> <out-dir> [--shaders DIR] [--fetch-fna] [--no-git] [--force]
          <pwnee> is a clone of PwneeStudios/Cloudberry-Kingdom (files read from the commit the series names,
          whatever is checked out), a GitHub "Download ZIP" of it, or an extracted copy. Writes the wasm
          repository's tree into <out-dir> (which must not exist, unless --force).
  verify  <wasm-repo> <pwnee> [--ref REF] [--shaders DIR]
          apply into a temporary directory and compare it, file by file, with the wasm repository at REF.

patches/wasm/ layout (all written by export; the series is the index):
  series          tab-separated, sorted by path; '#' lines are provenance
                    patch      <path>  diffs/<name>.patch      a unified diff (git format) of one Pwnee file
                    file       <path>  <mode>                  files/<path>: a file original to the wasm repo
                    derived    <path>  <sha256>  <recipe>      built from Pwnee's files; never stored here
                    delete     <path>                          a Pwnee file the wasm repo removes
                    submodule  <path>  <url>  <commit>         a pinned clone (FNA)
  subset.txt      <git blob sha1> TAB <path>: the Pwnee files the wasm repo imported (every one of them, patched
                  or not); apply checks each one against your copy, so a different Pwnee revision is refused
  diffs/, files/  as above
"""
import argparse
import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from typing import NoReturn

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATCH_DIR = os.path.join(REPO_ROOT, "patches", "wasm")

# Paths of the wasm repository that are its own packaging, not part of what gets built.
METADATA = ("README.md", "LICENSE.md", "NOTICE.md", ".gitignore", ".gitmodules", ".github/")
# Where the wasm repository may add files of its own.
ORIGINAL_ROOTS = ("Game/", "build/")
# Files compiled from Pwnee's sources: rebuilt by the user, never stored here.
DERIVED = {
    ".fxb": "fxc /T fx_2_0 {stem}.fx (the build: build/build.sh --fxc <fxc.exe>, or --shaders <dir>)",
}
# A new .cs file sharing more than this many long lines with Pwnee's sources is refused (pasted game code)
# unless --allow-copied names it.
COPIED_LINE_MIN_LEN = 45
COPIED_LINE_LIMIT = 5


def die(msg) -> NoReturn:
    print(msg, file=sys.stderr)
    sys.exit(1)


def git_bytes(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], check=True, stdout=subprocess.PIPE).stdout


def git(repo, *args):
    return git_bytes(repo, *args).decode("utf-8")


def blob_sha1(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def is_metadata(path):
    return any(path == m or (m.endswith("/") and path.startswith(m)) for m in METADATA)


def derived_recipe(path):
    stem, ext = os.path.splitext(os.path.basename(path))
    return DERIVED[ext].format(stem=stem) if ext in DERIVED else None


def patch_name(path):
    return path.replace("/", "-") + ".patch"


class GitBlobs:
    """Reads many blobs of one repository through a single `git cat-file --batch`."""

    def __init__(self, repo):
        self.proc = subprocess.Popen(["git", "-C", repo, "cat-file", "--batch"],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        assert self.proc.stdin and self.proc.stdout
        self.stdin, self.stdout = self.proc.stdin, self.proc.stdout

    def read(self, spec):
        self.stdin.write(spec.encode("utf-8") + b"\n")
        self.stdin.flush()
        header = self.stdout.readline().decode("utf-8").split()
        if len(header) < 3 or header[1] == "missing":
            return None
        data = self.stdout.read(int(header[2]))
        self.stdout.read(1)
        return data

    def need(self, spec):
        data = self.read(spec)
        if data is None:
            die(f"git object missing: {spec}")
        return data

    def close(self):
        self.stdin.close()
        self.proc.wait()


def ls_tree(repo, ref):
    """{path: (mode, type, sha)} for every entry of ref, recursively (submodules are 'commit' entries)."""
    out = {}
    for rec in git(repo, "ls-tree", "-r", "-z", ref).split("\0"):
        if rec:
            meta, path = rec.split("\t", 1)
            mode, typ, sha = meta.split()
            out[path] = (mode, typ, sha)
    return out


# ----------------------------------------------------------------------------------------------------- export
def cmd_export(a):
    repo = a.wasm_repo
    head = git(repo, "rev-parse", "--verify", a.ref + "^{commit}").strip()
    roots = git(repo, "rev-list", "--max-parents=0", head).split()
    if len(roots) != 1:
        die(f"expected one root commit in {repo}, found {len(roots)}")
    base = a.base and git(repo, "rev-parse", "--verify", a.base + "^{commit}").strip() or roots[0]
    subject = git(repo, "log", "-1", "--format=%s", base).strip()
    m = re.search(r"PwneeStudios/Cloudberry-Kingdom @ ([0-9a-f]{7,40})", subject)
    if not m:
        die(f"the base commit's subject does not name the Pwnee commit it imports: {subject!r}")
    pwnee_short = m.group(1)

    base_tree, head_tree = ls_tree(repo, base), ls_tree(repo, head)
    if any(typ != "blob" for _, typ, _ in base_tree.values()):
        die("the base commit holds something other than files")
    pwnee_full = git(a.pwnee, "rev-parse", "--verify", pwnee_short + "^{commit}").strip()
    theirs = ls_tree(a.pwnee, pwnee_full)
    bad = [p for p, (_, _, sha) in base_tree.items() if theirs.get(p, (None, None, None))[2] != sha]
    if bad:
        die(f"{len(bad)} base files differ from Pwnee {pwnee_full}, e.g. {bad[:3]}")
    print(f"base {base[:10]}: {len(base_tree)} files, every one equal to Pwnee {pwnee_full[:10]}")

    entries, refused, ignored = [], [], []
    for path in sorted(set(base_tree) | set(head_tree)):
        b, h = base_tree.get(path), head_tree.get(path)
        if b == h:
            continue
        if is_metadata(path):
            ignored.append(path)
            continue
        if b and not h:
            entries.append(("delete", path))
        elif b and h:
            if h[1] != "blob":
                refused.append(f"{path}: a Pwnee file became a {h[1]}")
            elif b[0] != h[0]:
                refused.append(f"{path}: mode changed {b[0]} -> {h[0]} (not supported)")
            else:
                entries.append(("patch", path))
        elif h is None:
            continue
        elif h[1] == "commit":
            entries.append(("submodule", path))
        elif derived_recipe(path):
            entries.append(("derived", path))
        elif not path.startswith(ORIGINAL_ROOTS):
            refused.append(f"{path}: new outside {', '.join(ORIGINAL_ROOTS)} (add it to METADATA or ORIGINAL_ROOTS)")
        else:
            entries.append(("file", path))

    # Pasted-code guard: game code may only ever leave as diff context.
    blobs = GitBlobs(repo)
    pwnee_lines = set()
    for path, (_, _, sha) in base_tree.items():
        if path.endswith(".cs"):
            for line in blobs.need(sha).decode("utf-8", "replace").replace("\r", "").split("\n"):
                line = line.strip()
                if len(line) >= COPIED_LINE_MIN_LEN:
                    pwnee_lines.add(line)
    for kind, path in entries:
        if kind == "file" and path.endswith(".cs") and path not in a.allow_copied:
            text = blobs.need(head_tree[path][2]).decode("utf-8", "replace").replace("\r", "")
            shared = {l.strip() for l in text.split("\n")} & pwnee_lines
            if len(shared) > COPIED_LINE_LIMIT:
                refused.append(f"{path}: {len(shared)} long lines equal Pwnee's (pasted code?); "
                               f"review it, then pass --allow-copied {path}")
    if refused:
        blobs.close()
        die("REFUSED, nothing written:\n  " + "\n  ".join(refused))

    tmp = tempfile.mkdtemp(prefix="wasm-patches-")
    try:
        series = [
            "# Written by scripts/wasm_patches.py export: do not edit by hand.",
            "# source\thttps://github.com/PeerInfinity/cloudberry-kingdom-wasm\t" + head,
            "# base\t" + base + "\tPwneeStudios/Cloudberry-Kingdom\t" + pwnee_full,
        ]
        submodules = {}
        if any(k == "submodule" for k, _ in entries):
            gm = blobs.need(f"{head}:.gitmodules").decode("utf-8")
            for name, key, val in re.findall(r'^submodule\.(.+)\.(path|url)=(.*)$',
                                             git_config_list(gm), re.M):
                submodules.setdefault(name, {})[key] = val
        for kind, path in entries:
            if kind == "patch":
                name = patch_name(path)
                diff = git_bytes(repo, "diff", "--no-renames", "--no-ext-diff", "--binary", "--full-index",
                                 base, head, "--", path)
                write(os.path.join(tmp, "diffs", name), diff)
                series.append(f"patch\t{path}\tdiffs/{name}")
            elif kind == "file":
                mode = head_tree[path][0]
                write(os.path.join(tmp, "files", path), blobs.need(head_tree[path][2]))
                series.append(f"file\t{path}\t{mode}")
            elif kind == "derived":
                data = blobs.need(head_tree[path][2])
                series.append(f"derived\t{path}\t{hashlib.sha256(data).hexdigest()}\t{derived_recipe(path)}")
            elif kind == "delete":
                series.append(f"delete\t{path}")
            elif kind == "submodule":
                url = next((s["url"] for s in submodules.values() if s.get("path") == path), None)
                if not url:
                    die(f"no .gitmodules url for {path}")
                series.append(f"submodule\t{path}\t{url}\t{head_tree[path][2]}")
        blobs.close()
        write(os.path.join(tmp, "series"), ("\n".join(series) + "\n").encode("utf-8"))
        write(os.path.join(tmp, "subset.txt"),
              "".join(f"{sha}\t{p}\n" for p, (_, _, sha) in sorted(base_tree.items())).encode("utf-8"))
        shutil.rmtree(PATCH_DIR, ignore_errors=True)
        shutil.copytree(tmp, PATCH_DIR)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    count = lambda k: sum(1 for kind, _ in entries if kind == k)
    print(f"exported {head[:10]} -> {os.path.relpath(PATCH_DIR, os.getcwd())}: {count('patch')} patches, "
          f"{count('file')} original files, {count('derived')} derived (not stored), {count('delete')} deletions, "
          f"{count('submodule')} submodules; subset {len(base_tree)} Pwnee files")
    if ignored:
        print(f"  not exported (the wasm repo's own packaging): {', '.join(ignored)}")


def git_config_list(text):
    """`git config -l` output for a .gitmodules text, without needing a file on disk."""
    return subprocess.run(["git", "config", "-l", "-f", "-"], input=text.encode("utf-8"), check=True,
                          stdout=subprocess.PIPE).stdout.decode("utf-8")


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


# ------------------------------------------------------------------------------------------------------ apply
def read_series():
    entries, prov = [], {}
    with open(os.path.join(PATCH_DIR, "series"), encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if line.startswith("# "):
                parts = line[2:].split("\t")
                if len(parts) > 1:
                    prov[parts[0]] = parts[1:]
            elif line:
                entries.append(line.split("\t"))
    subset = []
    with open(os.path.join(PATCH_DIR, "subset.txt"), encoding="utf-8") as f:
        for line in f:
            sha, path = line.rstrip("\n").split("\t", 1)
            subset.append((path, sha))
    return entries, prov, subset


class PwneeSource:
    """Pwnee's files from a git clone (at the series' commit), a GitHub ZIP, or an extracted directory."""

    def __init__(self, src, commit):
        self.kind, self.close = None, lambda: None
        if os.path.isdir(os.path.join(src, ".git")) or os.path.isfile(os.path.join(src, ".git")):
            if subprocess.run(["git", "-C", src, "cat-file", "-e", commit + "^{commit}"],
                              stderr=subprocess.DEVNULL).returncode != 0:
                die(f"{src} does not have Pwnee commit {commit} (git -C {src} fetch origin)")
            blobs = GitBlobs(src)
            self.kind, self.close = f"git clone {src} @ {commit[:10]}", blobs.close
            self.read = lambda p: blobs.read(f"{commit}:{p}")
        elif zipfile.is_zipfile(src):
            z = zipfile.ZipFile(src)
            names = [n for n in z.namelist() if not n.endswith("/")]
            tops = {n.split("/", 1)[0] for n in names}
            prefix = tops.pop() + "/" if len(tops) == 1 and all("/" in n for n in names) else ""
            index = set(names)
            self.kind, self.close = f"zip {src}", z.close
            self.read = lambda p: z.read(prefix + p) if prefix + p in index else None
        elif os.path.isdir(src):
            root = src
            if not os.path.isdir(os.path.join(root, "Game")):
                subs = [d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d, "Game"))]
                if len(subs) == 1:
                    root = os.path.join(root, subs[0])
            self.kind = f"directory {root}"

            def read(p):
                fp = os.path.join(root, p)
                if not os.path.isfile(fp):
                    return None
                with open(fp, "rb") as f:
                    return f.read()
            self.read = read
        else:
            die(f"not a git clone, a zip or a directory: {src}")


def apply(pwnee, out, shaders=None, fetch_fna=False, make_git=True, force=False, quiet=False):
    entries, prov, subset = read_series()
    pwnee_commit = prov["base"][2]
    log = (lambda *x: None) if quiet else print
    if os.path.exists(out):
        if not force:
            die(f"{out} exists (pass --force to replace it)")
        shutil.rmtree(out)
    os.makedirs(out)
    src = PwneeSource(pwnee, pwnee_commit)
    log(f"Pwnee files from {src.kind}")
    missing, wrong = [], []
    for path, sha in subset:
        data = src.read(path)
        if data is None:
            missing.append(path)
            continue
        if blob_sha1(data) != sha:
            wrong.append(path)
        write(os.path.join(out, path), data)
    src.close()
    if missing or wrong:
        shutil.rmtree(out)
        die(f"this is not Pwnee {pwnee_commit[:10]}: {len(missing)} files missing, {len(wrong)} differ "
            f"(e.g. {(missing + wrong)[:3]})")
    log(f"  {len(subset)} Pwnee files, every one checked against its git blob hash")

    if subprocess.run(["git", "init", "-q", out]).returncode != 0:
        die("git init failed")
    patches = [os.path.join(PATCH_DIR, e[2]) for e in entries if e[0] == "patch"]
    for path in (e[1] for e in entries if e[0] == "delete"):
        os.remove(os.path.join(out, path))
    # One `git apply` for every diff: all or nothing.
    r = subprocess.run(["git", "-C", out, "apply", "--whitespace=nowarn", *patches])
    if r.returncode != 0:
        die("git apply failed: the patch set does not fit these files")
    log(f"  {len(patches)} patches applied")
    nfiles = 0
    for e in entries:
        if e[0] == "file":
            dst = os.path.join(out, e[1])
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(os.path.join(PATCH_DIR, "files", e[1]), dst)
            if e[2] == "100755":
                os.chmod(dst, os.stat(dst).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            nfiles += 1
    log(f"  {nfiles} original files copied")

    derived = [e for e in entries if e[0] == "derived"]
    if shaders:
        bad = []
        for _, path, sha, _ in derived:
            fp = os.path.join(shaders, os.path.basename(path))
            if not os.path.isfile(fp):
                bad.append(f"{os.path.basename(path)} missing")
                continue
            data = open(fp, "rb").read()
            if hashlib.sha256(data).hexdigest() != sha:
                bad.append(f"{os.path.basename(path)} differs")
            write(os.path.join(out, path), data)
        log(f"  {len(derived) - len(bad)}/{len(derived)} derived files from {shaders} match the wasm repo's"
            + (f" (NOT: {', '.join(bad)})" if bad else ""))
    elif derived:
        log(f"  {len(derived)} derived files left out (compiled shaders): build with --fxc <fxc.exe> or "
            f"--shaders <dir>")

    for _, path, url, commit in (e for e in entries if e[0] == "submodule"):
        dst = os.path.join(out, path)
        if fetch_fna:
            subprocess.run(["git", "clone", "-q", url, dst], check=True)
            subprocess.run(["git", "-C", dst, "checkout", "-q", commit], check=True)
            subprocess.run(["git", "-C", dst, "submodule", "update", "-q", "--init", "--recursive"], check=True)
            log(f"  {path}: {url} @ {commit[:10]}")
        else:
            log(f"  {path} not fetched: clone {url} @ {commit[:10]} there (or --fetch-fna, or build --fna <clone>)")

    if make_git:
        env = dict(os.environ, GIT_AUTHOR_NAME="wasm_patches.py", GIT_AUTHOR_EMAIL="wasm-patches@localhost",
                   GIT_COMMITTER_NAME="wasm_patches.py", GIT_COMMITTER_EMAIL="wasm-patches@localhost",
                   GIT_AUTHOR_DATE="2000-01-01T00:00:00Z", GIT_COMMITTER_DATE="2000-01-01T00:00:00Z")
        exclude = [p for p in (e[1] for e in entries if e[0] == "submodule")]
        with open(os.path.join(out, ".git", "info", "exclude"), "a", encoding="utf-8") as f:
            f.write("".join(f"/{p}/\n" for p in exclude))
        subprocess.run(["git", "-C", out, "add", "-A", "--", ".", *[f":!{p}" for p in exclude]], check=True)
        subprocess.run(["git", "-C", out, "commit", "-q", "-m",
                        f"cloudberry-kingdom-wasm {prov['source'][1][:10]}, rebuilt from Pwnee {pwnee_commit[:10]}"],
                       check=True, env=env)
    return entries, prov


def cmd_apply(a):
    entries, prov = apply(a.pwnee, a.out_dir, a.shaders, a.fetch_fna, not a.no_git, a.force)
    wasm = prov["source"][1]
    print(f"\nDone: {a.out_dir} is cloudberry-kingdom-wasm {wasm[:10]}'s tree. Build the page with")
    print(f"  {a.out_dir}/build/build.sh --out site --build-id {wasm[:7]}-patched "
          + ("" if a.fetch_fna else "--fna <FNA clone> ")
          + ("" if a.shaders else "--fxc <fxc.exe>"))


# ----------------------------------------------------------------------------------------------------- verify
def cmd_verify(a):
    head = git(a.wasm_repo, "rev-parse", "--verify", a.ref + "^{commit}").strip()
    entries, prov, _ = read_series()
    if prov["source"][1] != head:
        print(f"note: the series was exported from {prov['source'][1][:10]}, comparing with {head[:10]}")
    tmp = tempfile.mkdtemp(prefix="wasm-verify-")
    out = os.path.join(tmp, "tree")
    try:
        apply(a.pwnee, out, a.shaders, False, False, False, quiet=True)
        want = {p: v for p, v in ls_tree(a.wasm_repo, head).items() if not is_metadata(p)}
        derived = {e[1] for e in entries if e[0] == "derived"}
        submods = {e[1] for e in entries if e[0] == "submodule"}
        have = set()
        for dirpath, dirnames, filenames in os.walk(out):
            dirnames[:] = [d for d in dirnames if d != ".git"]
            for fn in filenames:
                have.add(os.path.relpath(os.path.join(dirpath, fn), out).replace(os.sep, "/"))
        same, diff, absent, skipped = 0, [], [], 0
        for path, (mode, typ, sha) in sorted(want.items()):
            if typ == "commit":
                pin = next((e[3] for e in entries if e[0] == "submodule" and e[1] == path), None)
                (diff.append(f"{path}: pinned {pin} != {sha}") if pin != sha else None)
                continue
            if path in derived and not a.shaders:
                skipped += 1
                continue
            if path not in have:
                absent.append(path)
                continue
            data = open(os.path.join(out, path), "rb").read()
            exe = bool(os.stat(os.path.join(out, path)).st_mode & stat.S_IXUSR)
            if blob_sha1(data) != sha or exe != (mode == "100755"):
                diff.append(path)
            else:
                same += 1
        extra = sorted(have - set(want))
        print(f"verify against cloudberry-kingdom-wasm {head[:10]}: {same} files identical, "
              f"{len(diff)} differ, {len(absent)} absent, {len(extra)} extra, {len(submods)} submodule pins checked"
              + (f", {skipped} derived not compared (no --shaders)" if skipped else ""))
        for label, items in (("DIFFER", diff), ("ABSENT", absent), ("EXTRA", extra)):
            for p in items[:20]:
                print(f"  {label} {p}")
        sys.exit(0 if not (diff or absent or extra) else 1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export", help="rewrite patches/wasm/ from the wasm repository")
    e.add_argument("wasm_repo")
    e.add_argument("--ref", default="origin/main")
    e.add_argument("--base", help="the unmodified-import commit (default: the root commit)")
    e.add_argument("--pwnee", required=True, help="a Pwnee clone: the base commit must equal it file for file")
    e.add_argument("--allow-copied", action="append", default=[], metavar="PATH")
    ap = sub.add_parser("apply", help="rebuild the wasm repository's tree from Pwnee's files + patches/wasm/")
    ap.add_argument("pwnee")
    ap.add_argument("out_dir")
    ap.add_argument("--shaders", help="a directory of compiled .fxb files (checked against the series)")
    ap.add_argument("--fetch-fna", action="store_true", help="clone the pinned FNA into the tree")
    ap.add_argument("--no-git", action="store_true", help="leave out-dir without a git repository")
    ap.add_argument("--force", action="store_true")
    v = sub.add_parser("verify", help="apply to a temporary directory and compare with the wasm repository")
    v.add_argument("wasm_repo")
    v.add_argument("pwnee")
    v.add_argument("--ref", default="origin/main")
    v.add_argument("--shaders")
    a = p.parse_args()
    {"export": cmd_export, "apply": cmd_apply, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
