"""Published, scope-owned procedural resources in a dedicated local bare Git repository.

All revisions accepted by this API are full commit IDs in the published HEAD history.
``files`` lists user resources, not internal ownership and idempotency records. Callers
should offload these synchronous operations when using them from an async API.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from collections.abc import Mapping
from pathlib import Path

from sec.exceptions.errors import ProceduralError
from sec.utils.id import new_id

_INTERNAL = ".sec-memory"
_OWNER = f"{_INTERNAL}/owner.json"
_OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")


class RepoStore:
    """Local Git-as-memory storage; only a successful HEAD CAS publishes a write.

    七个核心方法（本质是 git 命令封装，均同步本地 I/O；异步调用方用 asyncio.to_thread 包装）：
    - read(path, revision)：读已发布内容（USER.md/规则/技能正文），git ls-tree + cat-file
    - files(prefix, revision)：列用户资源（技能目录发现），git ls-tree 过滤内部记录
    - receipt(source)：查来源回执（Git 成功而进度失败后的断点恢复），git log --diff-filter=A
    - publish(changes, ...)：发布规则/技能变更（维护器提交），git commit-tree + update-ref CAS
    - history(limit)：版本历史（最新在前），git log
    - diff(old, new)：版本差异，git diff
    - restore(revision, ...)：恢复旧版本（新 commit 不改写历史），重建 tree/commit
    """

    def __init__(self, path: str | Path, *, scope: str, initialize: bool = False) -> None:
        if not isinstance(scope, str) or not scope:
            raise ProceduralError("repository scope must be a nonempty string")
        self._scope = scope
        self._path = Path(os.path.abspath(self._safe_location(Path(path))))
        try:
            if not self._path.exists():
                if not initialize:
                    raise ProceduralError("procedural repository does not exist")
                self._path.mkdir(parents=True)
            self._check_storage()
            if not any(self._path.iterdir()):
                if not initialize:
                    raise ProceduralError("procedural repository is not initialized")
                self._git("init", "--bare", "--template=", str(self._path))
                self._initialize()
            self._validate_repository()
            self._snapshot(self.revision)
        except OSError as exc:
            raise ProceduralError(f"could not open procedural repository: {exc}") from exc

    @staticmethod
    def _safe_location(path: Path) -> Path:
        if ".." in path.parts:
            raise ProceduralError("repository path must not contain traversal")
        absolute = Path(os.path.abspath(path))
        for component in (absolute, *absolute.parents):
            if component.is_symlink():
                raise ProceduralError(f"repository path contains a symlink: {component}")
        return absolute

    def _check_storage(self) -> None:
        self._safe_location(self._path)
        if not self._path.is_dir():
            raise ProceduralError("repository path must be a directory")

        # Git follows filesystem links (including object alternates), not just tree links.
        def inaccessible(error: OSError) -> None:
            raise ProceduralError(f"could not inspect repository storage: {error}") from error

        for root, directories, files in os.walk(
            self._path, followlinks=False, onerror=inaccessible
        ):
            for name in (*directories, *files):
                entry = Path(root) / name
                if entry.is_symlink():
                    raise ProceduralError(f"repository contains a symlink: {entry}")
        if (self._path / "objects/info/alternates").exists():
            raise ProceduralError("repository object alternates are not allowed")

    def _validate_repository(self) -> None:
        if not (self._path / "HEAD").is_file() or not (self._path / "config").is_file():
            raise ProceduralError("expected a dedicated bare procedural repository")
        config = self._git(
            "config", "--no-includes", "--file", str(self._path / "config"), "--list"
        ).decode("utf-8")
        for line in config.splitlines():
            key = line.partition("=")[0].lower()
            if key.startswith(("include.", "includeif.", "extensions.")) or key == "core.worktree":
                raise ProceduralError(f"unsafe repository configuration: {key}")
        if self._git("rev-parse", "--is-bare-repository").strip() != b"true":
            raise ProceduralError("expected a dedicated bare procedural repository")

    def _git(self, *arguments: str, data: bytes | None = None, index: Path | None = None) -> bytes:
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env.update(
            {
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_SYSTEM": os.devnull,
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_NO_REPLACE_OBJECTS": "1",
                "GIT_GRAFT_FILE": os.devnull,
                "GIT_NO_LAZY_FETCH": "1",
                "GIT_ALLOW_PROTOCOL": "",
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_AUTHOR_NAME": "SEC Memory",
                "GIT_AUTHOR_EMAIL": "sec-memory@localhost",
                "GIT_COMMITTER_NAME": "SEC Memory",
                "GIT_COMMITTER_EMAIL": "sec-memory@localhost",
                "LC_ALL": "C",
            }
        )
        if index is not None:
            env["GIT_INDEX_FILE"] = str(index)
        command = [
            "git",
            "--no-pager",
            "--git-dir",
            str(self._path),
            "-c",
            f"core.hooksPath={os.devnull}",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "user.name=SEC Memory",
            "-c",
            "user.email=sec-memory@localhost",
            "-c",
            "core.logAllRefUpdates=true",
            "-c",
            "log.showSignature=false",
            "-c",
            "protocol.allow=never",
            *arguments,
        ]
        try:
            result = subprocess.run(
                command,
                input=data,
                capture_output=True,
                cwd=self._path,
                env=env,
                check=False,
            )
        except OSError as exc:
            raise ProceduralError(f"Git {arguments[0]} could not run: {exc}") from exc
        if result.returncode:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise ProceduralError(f"Git {arguments[0]} failed ({result.returncode}): {detail}")
        return result.stdout

    @staticmethod
    def _path_name(path: str, *, internal: bool = False) -> str:
        if (
            not isinstance(path, str)
            or not path
            or "\\" in path
            or any(ord(char) < 32 or ord(char) == 127 for char in path)
            or any(part in ("", ".", "..") or part.startswith("-") for part in path.split("/"))
            or any(part.lower() == ".git" for part in path.split("/"))
        ):
            raise ProceduralError(f"unsafe relative POSIX resource path: {path!r}")
        if not internal and path.split("/")[0].lower() == _INTERNAL:
            raise ProceduralError("internal memory records cannot be modified")
        try:
            path.encode("utf-8")
        except UnicodeError as exc:
            raise ProceduralError(f"invalid resource path: {exc}") from exc
        return path

    @staticmethod
    def _oid(revision: str) -> str:
        if not isinstance(revision, str) or not _OID.fullmatch(revision):
            raise ProceduralError("revision must be a full lowercase commit ID")
        return revision

    @property
    def path(self) -> Path:
        """Absolute path to the dedicated bare repository."""
        return self._path

    @property
    def scope(self) -> str:
        """Persisted ownership scope validated when opening this repository."""
        return self._scope

    @property
    def revision(self) -> str:
        """The currently published commit ID."""
        self._check_storage()
        return self._oid(self._git("rev-parse", "--verify", "HEAD^{commit}").decode().strip())

    def _published(self, revision: str | None) -> str:
        current = self.revision
        if revision is None:
            return current
        self._oid(revision)
        self._git("merge-base", "--is-ancestor", revision, current)
        if self._git("cat-file", "-t", revision).strip() != b"commit":
            raise ProceduralError("revision must identify a published commit")
        return revision

    @staticmethod
    def _text(data: bytes) -> str:
        try:
            return data.decode("utf-8")
        except UnicodeError as exc:
            raise ProceduralError(f"procedural resource is not UTF-8: {exc}") from exc

    def _blob(self, oid: str) -> str:
        return self._text(self._git("cat-file", "blob", oid))

    def _snapshot(self, revision: str) -> dict[str, str]:
        entries: dict[str, str] = {}
        for entry in self._git("ls-tree", "-r", "-z", "--full-tree", revision).split(b"\0"):
            if not entry:
                continue
            header, raw_path = entry.split(b"\t", 1)
            mode, kind, oid = header.split(b" ")
            path = self._path_name(self._text(raw_path), internal=True)
            if kind != b"blob" or mode not in (b"100644", b"100755"):
                raise ProceduralError(f"nonregular resource (symlink or submodule): {path}")
            entries[path] = oid.decode("ascii")
        if _OWNER not in entries:
            raise ProceduralError("repository has no tracked memory ownership record")
        try:
            owner = json.loads(self._blob(entries[_OWNER]))
        except ValueError as exc:
            raise ProceduralError(f"invalid memory ownership record: {exc}") from exc
        if owner != {"scope": self._scope}:
            raise ProceduralError("procedural repository scope mismatch")
        return entries

    def read(self, path: str, *, revision: str | None = None) -> str | None:
        """Read a regular UTF-8 blob from a published version.

        Example:
            latest = store.read("USER.md")                      # 读当前 HEAD
            pinned = store.read("USER.md", revision=commit)     # 读指定历史版本
            assert store.read("missing.md") is None             # 不存在返回 None
        """
        self._path_name(path, internal=True)
        entries = self._snapshot(self._published(revision))
        oid = entries.get(path)
        return self._blob(oid) if oid is not None else None

    def files(self, prefix: str = "", *, revision: str | None = None) -> tuple[str, ...]:
        """List sorted user resource paths with the given literal prefix.

        Example:
            store.files()            # → ("profile.md", "rules/执行.md")  全部用户资源
            store.files("rules/")    # → ("rules/执行.md",)              按前缀过滤
        """
        if prefix:
            self._path_name(prefix.removesuffix("/"), internal=True)
        entries = self._snapshot(self._published(revision))
        return tuple(sorted(p for p in entries if self._user_resource(p) and p.startswith(prefix)))

    @staticmethod
    def _user_resource(path: str) -> bool:
        return path.split("/")[0].lower() != _INTERNAL

    @staticmethod
    def _receipt_path(source: str) -> str:
        if not isinstance(source, str):
            raise ProceduralError("publication source must be a string")
        try:
            digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
        except UnicodeError as exc:
            raise ProceduralError(f"invalid source identity: {exc}") from exc
        return f"{_INTERNAL}/receipts/{digest}.json"

    def receipt(self, source: str, *, revision: str | None = None) -> str | None:
        """Return the original publication commit for this opaque source identity.

        Example:
            commit = store.receipt(source)   # 已发布 → commit id；未发布 → None
            # 断点恢复：Git 成功而 Session 进度失败时，重试先查回执，有则跳过重复提取
        """
        path = self._receipt_path(source)
        selected = self._published(revision)
        entries = self._snapshot(selected)
        if path not in entries:
            return None
        try:
            identity = json.loads(self._blob(entries[path]))
        except ValueError as exc:
            raise ProceduralError(f"invalid publication receipt: {exc}") from exc
        if identity != {"source": source}:
            raise ProceduralError("publication receipt source identity mismatch")
        return self._oid(
            self._git("log", "-1", "--format=%H", "--diff-filter=A", selected, "--", path)
            .decode()
            .strip()
        )

    def _index_changes(self, index: Path, changes: Mapping[str, str | None]) -> None:
        records = bytearray()
        for path, content in sorted(changes.items(), key=lambda item: item[1] is not None):
            if content is None:
                records.extend(f"0 {'0' * 40}\t{path}\0".encode())
            else:
                try:
                    data = content.encode("utf-8")
                except UnicodeError as exc:
                    raise ProceduralError(f"invalid resource text: {exc}") from exc
                oid = self._git("hash-object", "-w", "--stdin", data=data).decode().strip()
                records.extend(f"100644 {oid}\t{path}\0".encode())
        if records:
            self._git("update-index", "-z", "--index-info", data=bytes(records), index=index)

    def _commit(self, tree: str, *, parent: str | None, reason: str) -> str:
        parents = ("-p", parent) if parent is not None else ()
        try:
            message = f"{reason.strip()}\n".encode()
        except UnicodeError as exc:
            raise ProceduralError(f"invalid publication reason: {exc}") from exc
        return self._oid(self._git("commit-tree", tree, *parents, data=message).decode().strip())

    def _initialize(self) -> None:
        index = self._path / f"sec-memory-index-{new_id()}"
        try:
            self._git("read-tree", "--empty", index=index)
            self._index_changes(index, {_OWNER: json.dumps({"scope": self._scope}) + "\n"})
            tree = self._git("write-tree", index=index).decode().strip()
            commit = self._commit(tree, parent=None, reason="Initialize procedural memory")
            self._git("update-ref", "HEAD", commit, "0" * 40)
        finally:
            index.unlink(missing_ok=True)
            index.with_name(index.name + ".lock").unlink(missing_ok=True)

    def publish(
        self,
        changes: Mapping[str, str | None],
        *,
        source: str,
        reason: str,
        expected_revision: str,
    ) -> str:
        """Publish actual resource changes with a receipt and atomic HEAD comparison.

        A source replay returns its original commit, even if the caller's expected
        revision is stale. No-ops do not consume a source or create a commit.

        Example:
            commit = store.publish(
                {"USER.md": "用中文回答\n", "rules/old.md": None},  # None=删除
                source="alice|s1|e2|identity",
                reason="用户采纳了简洁回复规则",
                expected_revision=store.revision,
            )
            # 并发冲突抛 ProceduralError：expected_revision 与 HEAD 不一致
        """
        receipt_path = self._receipt_path(source)
        self._oid(expected_revision)
        if not isinstance(reason, str) or not reason.strip() or "\0" in reason:
            raise ProceduralError("publication reason must be nonempty text without NUL")
        changes = dict(changes)
        for path, content in changes.items():
            self._path_name(path)
            if content is not None and not isinstance(content, str):
                raise ProceduralError("resource content must be text or None")
        previous = self.receipt(source)
        if previous is not None:
            return previous
        current = self.revision
        if current != expected_revision:
            raise ProceduralError(
                f"revision conflict: expected {expected_revision}, published HEAD is {current}"
            )
        self._snapshot(current)
        index = self._path / f"sec-memory-index-{new_id()}"
        try:
            self._git("read-tree", current, index=index)
            self._index_changes(index, changes)
            tree = self._git("write-tree", index=index).decode().strip()
            if tree == self._git("rev-parse", f"{current}^{{tree}}").decode().strip():
                # Even a no-op must not silently acknowledge an intervening writer.
                self._git("update-ref", "HEAD", current, current)
                return current
            self._index_changes(index, {receipt_path: json.dumps({"source": source}) + "\n"})
            tree = self._git("write-tree", index=index).decode().strip()
            commit = self._commit(tree, parent=current, reason=reason)
            self._git("update-ref", "HEAD", commit, current)
            return commit
        except OSError as exc:
            raise ProceduralError(f"could not publish procedural memory: {exc}") from exc
        finally:
            index.unlink(missing_ok=True)
            index.with_name(index.name + ".lock").unlink(missing_ok=True)

    def history(self, limit: int = 20) -> tuple[str, ...]:
        """Return published commits, newest first.

        Example:
            store.history()      # → (最新 commit, ..., 次新 commit)
            store.history(3)     # → 最近 3 个 commit
        """
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
            raise ProceduralError("history limit must be a nonnegative integer")
        current = self.revision
        self._snapshot(current)
        if limit == 0:
            return ()
        return tuple(self._git("log", f"-{limit}", "--format=%H", current, "--").decode().split())

    def diff(self, old: str, new: str) -> str:
        """Return a textual Git diff between two published commits.

        Example:
            store.diff(commit_a, commit_b)   # → "- 旧规则\n+ 新规则"
        """
        old, new = self._published(old), self._published(new)
        self._snapshot(old)
        self._snapshot(new)
        return self._text(self._git("diff", "--no-ext-diff", "--no-textconv", old, new, "--"))

    def restore(self, revision: str, *, source: str, reason: str, expected_revision: str) -> str:
        """Append a restored user-resource version, retaining current internal records.

        Example:
            restored = store.restore(
                old_commit,
                source="restore_<uuid>",
                reason="回滚到上一版规则",
                expected_revision=store.revision,
            )
            # 创建新 commit（不改写历史），保留当前所有来源回执
        """
        target = self._snapshot(self._published(revision))
        current = self._snapshot(self._published(expected_revision))
        changes: dict[str, str | None] = {
            path: None for path in current if self._user_resource(path)
        }
        changes.update(
            {path: self._blob(oid) for path, oid in target.items() if self._user_resource(path)}
        )
        return self.publish(
            changes, source=source, reason=reason, expected_revision=expected_revision
        )
