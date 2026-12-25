"""Pure, testable formatting for MO2 Hardlinker previews and reports."""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .domains import (
    DOMAINS,
    FRAMEWORKS_PLUGINS,
    LOAD_ORDER_REGISTRY,
    LOGS_EPHEMERAL,
    PROTECTED_BASEGAME,
    USER_CONFIGS,
    classify_row,
    domain_for_path,
)
from .external_rules import apply_rules


def _format_mtime(value: Any) -> str:
    try:
        import datetime as _dt
        return _dt.datetime.fromtimestamp(int(value) / 1e9).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError, OverflowError):
        return "-"


def _modlist_detail_lines(modlist: Any) -> List[str]:
    info = _safe_dict(modlist)
    if not info:
        return []
    lines = ["", "Archive modlist:"]
    lines.append(f"  Source: {info.get('display') or info.get('source', 'none')}")
    missing = _safe_list(info.get("missingArchives"))
    stale = _safe_list(info.get("staleArchives"))
    if missing:
        lines.append(f"  Active archives missing from list ({format_int(len(missing))}):")
        lines.extend(f"    {item}" for item in missing[:50])
    if stale:
        lines.append(f"  Listed archives not active/present ({format_int(len(stale))}):")
        lines.extend(f"    {item}" for item in stale[:50])
    for warning in _safe_list(info.get("warnings")):
        lines.append(f"  Warning: {warning}")
    return lines


def _modlist_warnings(modlist: Any) -> List[str]:
    info = _safe_dict(modlist)
    warnings = [str(item) for item in _safe_list(info.get("warnings"))]
    missing = _safe_list(info.get("missingArchives"))
    stale = _safe_list(info.get("staleArchives"))
    if missing:
        preview = ", ".join(str(x) for x in missing[:8])
        more = f" (+{len(missing) - 8} more)" if len(missing) > 8 else ""
        warnings.append(
            f"{format_int(len(missing))} active archive(s) are not listed in the archive modlist: "
            f"{preview}{more}"
        )
    if stale:
        warnings.append(
            f"{format_int(len(stale))} archive modlist line(s) name archives that are not active/present."
        )
    return warnings


UI_SETTING_DEFAULTS = {
    "popupEnabled": True,
    "autoCloseSeconds": 8,
    "reviewMaximized": True,
    "actionMenuMinWidth": 320,
}


def normalize_ui_settings(values: Any = None) -> Dict[str, Any]:
    source = values if isinstance(values, dict) else {}

    def flag(key):
        value = source.get(key, UI_SETTING_DEFAULTS[key])
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        if isinstance(value, str):
            text = value.strip().lower()
            if text in ("1", "true", "yes", "on"):
                return True
            if text in ("0", "false", "no", "off"):
                return False
        return UI_SETTING_DEFAULTS[key]

    def bounded(key, low, high):
        value = source.get(key, UI_SETTING_DEFAULTS[key])
        try:
            number = int(value)
        except (TypeError, ValueError):
            number = UI_SETTING_DEFAULTS[key]
        return max(low, min(high, number))

    return {
        "popupEnabled": flag("popupEnabled"),
        "autoCloseSeconds": bounded("autoCloseSeconds", 0, 300),
        "reviewMaximized": flag("reviewMaximized"),
        "actionMenuMinWidth": bounded("actionMenuMinWidth", 160, 1600),
    }


@dataclass(frozen=True)
class DeployRowModel:
    key: str
    path: str
    mod: str
    size: Optional[int]
    deploy_action: str


@dataclass(frozen=True)
class PreviewModel:
    title: str
    subtitle: str
    rows: Tuple[Tuple[str, str], ...]
    warnings: Tuple[str, ...]
    details: str
    confirm_label: Optional[str]
    can_confirm: bool
    mode: str
    review: Optional["ExternalReviewModel"] = None
    badges: Tuple["DomainBadge", ...] = ()
    restore_counts: Tuple[Tuple[str, int], ...] = ()
    deploy_rows: Tuple[DeployRowModel, ...] = ()
    deploy_counts: Tuple[Tuple[str, int], ...] = ()
    offer_cleanup: bool = False


@dataclass(frozen=True)
class ExternalRowModel:
    key: str
    path: str
    mod: str
    status: str
    status_label: str
    staging_path: str
    staging_mod: Optional[str]
    staging_size: Optional[int]
    staging_mtime_ns: Optional[int]
    game_size: Optional[int]
    game_mtime_ns: Optional[int]
    diff: str
    diff_note: str
    fallback_warnings: Tuple[str, ...]
    in_mod_folder: bool
    matched_rule: Optional[str] = None
    default_action: Optional[str] = None
    domain: str = FRAMEWORKS_PLUGINS
    framework_tag: Optional[str] = None
    proof: str = ""
    tooltip: str = ""
    baseline: bool = False
    backup: str = "missing"
    method: str = "hardlink"
    st_ino: Optional[int] = None
    st_dev: Optional[int] = None
    st_nlink: Optional[int] = None
    sha256: Optional[str] = None
    mutable_rule: Optional[str] = None
    source: str = ""
    owner: str = ""
    legacy_keep_mapped: bool = False
    blocked: bool = False
    ephemeral: bool = False
    deploy_nlink: Optional[int] = None
    live_nlink: Optional[int] = None
    informational: bool = False
    read_only: bool = False
    generated: bool = False
    overwrite_path: str = ""
    incoming_path: str = ""
    blocked_reason: str = ""
    size: Optional[int] = None


@dataclass(frozen=True)
class DomainBadge:
    domain: str
    text: str
    count: int
    blocked: bool
    tooltip: str


@dataclass(frozen=True)
class ExternalGroupModel:
    label: str
    status: str
    keys: Tuple[str, ...]


@dataclass(frozen=True)
class ExternalReviewModel:
    rows: Tuple[ExternalRowModel, ...]
    groups: Tuple[ExternalGroupModel, ...]
    title: str = "External Changes"


@dataclass(frozen=True)
class CleanupRowModel:
    key: str
    path: str
    mod: str
    status: str
    size: Optional[int]
    reason: str = ""


@dataclass(frozen=True)
class CleanupReviewModel:
    rows: Tuple[CleanupRowModel, ...]
    groups: Tuple[ExternalGroupModel, ...] = ()
    title: str = "Clean-up Baseline"


@dataclass(frozen=True)
class StatusStripState:
    pill_text: str
    pill_tooltip: str
    review_visible: bool
    review_label: str
    restore_action_label: Optional[str]
    warning: bool
    review_count: int


@dataclass(frozen=True)
class ResultModel:
    title: str
    subtitle: str
    rows: Tuple[Tuple[str, str], ...]
    warnings: Tuple[str, ...]
    details: str


@dataclass(frozen=True)
class ToolbarState:
    state: str
    primary_label: str
    primary_action: str
    primary_tooltip: str
    status_text: str
    warning: bool
    launch_enabled: bool
    redeploy_enabled: bool = False
    review_count: int = 0
    review_visible: bool = False
    restore_action_label: Optional[str] = None


def format_int(value: Any) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "0"


def format_bytes(value: Any) -> str:
    try:
        size = float(int(value))
    except (TypeError, ValueError):
        return "0 B"
    units = ("B", "KiB", "MiB", "GiB", "TiB")
    index = 0
    while abs(size) >= 1024.0 and index < len(units) - 1:
        size /= 1024.0
        index += 1
    if index == 0:
        return f"{int(size)} B"
    return f"{size:.1f} {units[index]}"


def _count_phrase(value: Any, singular: str, plural: Optional[str] = None) -> str:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = 0
    word = singular if number == 1 else (plural or singular + "s")
    return f"{format_int(number)} {word}"


def format_duration(seconds: Any) -> str:
    try:
        value = max(0.0, float(seconds))
    except (TypeError, ValueError):
        value = 0.0
    if value < 60:
        return f"{value:.1f}s"
    minutes, remainder = divmod(int(round(value)), 60)
    return f"{minutes}m {remainder}s"


def _safe_list(value: Any) -> List[Any]:
    return list(value) if isinstance(value, (list, tuple, set)) else []


def _safe_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _row_value(row: Any, key: str, default=None):
    if isinstance(row, dict):
        return row.get(key, default)
    return getattr(row, key, default)


def _backup_state(row: Any) -> str:
    backup = _row_value(row, "backup", None)
    if backup in (True, "ok", "present", "verified"):
        return "present (sha ok)"
    if backup in ("corrupt", "sha-mismatch"):
        return "corrupt"
    if isinstance(backup, str) and backup.startswith("present"):
        return backup
    return "missing"


def proof_tokens(row: Any) -> List[str]:
    status = str(_row_value(row, "status", "") or "")
    path = str(_row_value(row, "path", _row_value(row, "key", "")) or "").replace("\\", "/").lower()
    if path.endswith("archive/pc/mod/modlist.txt"):
        return ["GEN · modlist"]
    if status == "new_unmanaged":
        return ["NEW · untracked"]
    if status == "deleted_runtime":
        return ["DEL · missing"]
    if status == "srcdeleted":
        return ["SRC · missing"]
    tokens: List[str] = []
    method = str(_row_value(row, "method", "") or "").lower()
    if not method:
        method = "copy" if _row_value(row, "mutable_rule") or _row_value(row, "mutableRule") else "hardlink"
    baseline = bool(_row_value(row, "baseline", False))
    backup_desc = _backup_state(row)
    if baseline and backup_desc == "missing":
        tokens.append("RO · no backup")
    modified_flag = _row_value(row, "modified", None)
    if modified_flag is None:
        modified = status in ("runtime_modified", "both_changed")
    else:
        modified = bool(modified_flag)
    if method == "copy":
        if (_row_value(row, "fallbackReason", None) or _row_value(row, "fallbackReason", None)
                or _row_value(row, "fallback", False)):
            tokens.append("CP · fallback")
        else:
            tokens.append("CP · modified" if modified else "CP · SHA ok")
        if _row_value(row, "mutable_rule") or _row_value(row, "mutableRule") or _row_value(row, "mutable_class"):
            tokens.append("MUT · copy")
    else:
        if status in ("refchange", "both_changed") or bool(_row_value(row, "broken", False)):
            tokens.append("HL · broken")
        else:
            nlink = _row_value(row, "st_nlink", None)
            if nlink is None:
                nlink = _row_value(row, "nlinkAfterDeploy", _row_value(row, "nlink", 1))
            try:
                nlink = int(nlink)
            except (TypeError, ValueError):
                nlink = 1
            tokens.append("HL · orphaned" if nlink == 1 else f"HL · nlink {nlink}")
    if backup_desc.startswith("present"):
        tokens.append("BK · ok")
    return tokens


def proof_token(row: Any) -> str:
    return " | ".join(proof_tokens(row))


def row_tooltip(row: Any, mode: str = "redeploy") -> str:
    from .review_state import ACTION_LABELS, STATUS_LABELS, initial_default, is_blocked

    info = classify_row(row) if isinstance(row, dict) else {
        "domain": _row_value(row, "domain", FRAMEWORKS_PLUGINS),
        "frameworkTag": _row_value(row, "framework_tag", _row_value(row, "frameworkTag")),
        "baseline": bool(_row_value(row, "baseline", False)),
    }
    status = str(_row_value(row, "status", "") or "")
    status_label = STATUS_LABELS.get(status, status)
    path = str(_row_value(row, "path", _row_value(row, "key", "")) or "")
    owner = str(_row_value(row, "owner", _row_value(row, "mod", "Unmanaged")) or "Unmanaged")
    domain = info.get("domain")
    baseline = bool(info.get("baseline")) or bool(_row_value(row, "baseline", False))
    backup_desc = _backup_state(row) if baseline else "n/a (not baseline)"
    method = str(_row_value(row, "method", "hardlink") or "hardlink")
    st_ino = _row_value(row, "st_ino", _row_value(row, "inode", "unknown"))
    st_dev = _row_value(row, "st_dev", _row_value(row, "dev", "unknown"))
    st_nlink = _row_value(row, "st_nlink", _row_value(row, "nlinkAfterDeploy", "unknown"))
    deploy_nlink = _row_value(row, "deploy_nlink", None)
    if deploy_nlink is None:
        deploy_nlink = _row_value(row, "nlinkAfterDeploy", st_nlink)
    if status == "deleted_runtime":
        live_nlink = "0 (missing)"
    elif _row_value(row, "live_nlink", None) is not None:
        live_nlink = _row_value(row, "live_nlink")
    else:
        live_nlink = st_nlink
    rule = _row_value(row, "mutable_rule", _row_value(row, "mutableRule")) or "none"
    source = _row_value(row, "source", _row_value(row, "stagingPath", _row_value(row, "staging_path", ""))) or "unknown"
    generated = bool(_row_value(row, "generated", False))
    ephemeral = bool(_row_value(row, "ephemeral", False)) or domain == LOGS_EPHEMERAL
    informational = bool(_row_value(row, "informational", False))
    read_only = bool(_row_value(row, "readOnly", _row_value(row, "read_only", False)))
    blocked_reason = str(_row_value(row, "blockedReason", _row_value(row, "blocked_reason", "")) or "")
    default = initial_default({
        "status": status,
        "domain": domain,
        "baseline": baseline,
        "backup": _row_value(row, "backup", "missing"),
        "blocked": bool(_row_value(row, "blocked", False)),
        "generated": generated,
        "ephemeral": ephemeral,
        "informational": informational,
        "readOnly": read_only,
        "matchedRule": _row_value(row, "matchedRule", _row_value(row, "matched_rule")),
        "ruleDefaultAction": _row_value(row, "ruleDefaultAction", _row_value(row, "default_action")),
    }, mode)
    if default:
        label = ACTION_LABELS.get(default, default)
    elif informational or read_only:
        label = "Info only"
    else:
        label = "Blocked (no default action)"
    if mode == "restore":
        if is_blocked(row) or status in ("pending_mod_collision", "blocked", "protected"):
            reason = f" ({blocked_reason})" if blocked_reason else ""
            next_text = f"Blocked{reason}: Restore will not move or delete this file."
        elif informational or status == "deleted_runtime":
            next_text = "Info only: Restore drops the manifest entry. No relink or restore from staging is needed."
        elif status == "overwrite_conflict":
            next_text = ("Keep Both (save incoming to reports): existing overwrite/ target stays. "
                         "Incoming game file is saved under reports.")
        elif status == "new_unmanaged":
            next_text = f"{label}: new unmanaged file. Move to Overwrite captures it once without relinking."
        elif ephemeral or status == "ephemeral":
            next_text = (f"{label}: log or ephemeral file. Move to Overwrite captures it once, "
                         "Ignore leaves it on disk, Clean deletes after confirmation.")
        elif status in ("runtime_modified", "refchange", "both_changed", "srcdeleted"):
            next_text = (f"{label}: target diverged or source missing. Move to Overwrite captures "
                         "the game file once, Leave on disk skips it.")
        else:
            next_text = f"{label}: Restore will apply the selected action."
    elif status == "new_unmanaged":
        next_text = f"{label}: new runtime file moves to overwrite/ without touching basegame files."
    elif status == "deleted_runtime":
        next_text = f"{label}: Restore or Redeploy will keep the runtime deletion."
    elif status == "srcdeleted":
        next_text = f"{label}: staging source is missing. Move the game copy to overwrite or delete only with a verified backup."
    elif status in ("refchange", "both_changed"):
        next_text = f"{label}: game target diverged from the manifest. Overwrite copies the game file over staging, backs up staging, and relinks."
    elif baseline and backup_desc == "missing":
        next_text = "Restore will refuse to unlink this baseline file because no verified backup exists."
    elif status in ("pending_mod_collision", "blocked", "protected"):
        next_text = "Redeploy or Restore will not move or delete this file until the block is resolved."
    else:
        next_text = f"{label}: Redeploy will apply the selected action and back up the replaced file."
    what = f"{status_label} ({status or 'unknown'})"
    lines = [
        f"Path: {path}",
        f"Class: {domain} / {info.get('frameworkTag') or 'none'}",
        f"What happened: {what}",
        f"Owner: {owner}",
        f"Baseline: {'yes' if baseline else 'no'}. Backup: {backup_desc}",
        f"Method: {method}. st_ino={st_ino}. st_dev={st_dev}. Deploy nlink: {deploy_nlink}. Live nlink: {live_nlink}",
        f"Rule: {rule}. Source: {source}",
    ]
    if status == "overwrite_conflict":
        existing = _row_value(row, "overwritePath", _row_value(row, "overwrite_path", "")) or "unknown"
        incoming = _row_value(row, "incomingPath", _row_value(row, "incoming_path", "")) or path
        lines.append(f"Existing overwrite target: {existing}")
        lines.append(f"Incoming game file: {incoming}")
    if mode == "restore" and blocked_reason:
        lines.append(f"Blocked reason: {blocked_reason}")
    if method == "copy" and _row_value(row, "fallbackReason", None):
        lines.append(f"Fallback copy: {_row_value(row, 'fallbackReason')}. Target stays an independent copy.")
    elif mode == "restore":
        lines.append("Hardlink rule: Restore does not relink captured files after capture.")
    elif method != "copy":
        lines.append("Hardlink rule: in-place edits reflect directly in staging and are not flagged as drift.")
    lines.append(f"Next: {next_text}")
    return "\n".join(lines)


def _badge_for_domain(domain: str, rows: Sequence[Any]) -> DomainBadge:
    domain_rows = []
    for row in rows:
        info = classify_row(row) if isinstance(row, dict) else {
            "domain": _row_value(row, "domain", FRAMEWORKS_PLUGINS),
            "baseline": bool(_row_value(row, "baseline", False)),
        }
        if info.get("domain") == domain:
            domain_rows.append(row)
    blocked = any(
        str(_row_value(row, "status", "")) in ("pending_mod_collision", "blocked", "protected")
        or bool(_row_value(row, "blocked", False))
        for row in domain_rows
    )
    if domain == PROTECTED_BASEGAME:
        count = sum(
            1 for row in domain_rows
            if str(_row_value(row, "status", "")) not in ("ignored", "ephemeral")
        )
        text = f"Basegame: {format_int(count)} changed"
        if blocked:
            text = f"Basegame: {format_int(count)} blocked"
        tooltip = (
            "Baseline keys include bin/x64/Cyberpunk2077.exe, archive/pc/content, r6/cache. "
            "Restore refuses unlink without a verified backup."
        )
    elif domain == LOGS_EPHEMERAL:
        count = sum(1 for row in domain_rows if str(_row_value(row, "status", "")) in ("ephemeral", "ignored") or _row_value(row, "ephemeral", False))
        text = f"Logs: {format_int(count)} to overwrite"
        tooltip = ("Move to Overwrite captures logs to overwrite/ when Restore cleans the game root. "
                   "Clean is destructive and only allowed for non-baseline files.")
    else:
        count = sum(
            1 for row in domain_rows
            if str(_row_value(row, "status", "")) in (
                "runtime_modified", "both_changed", "deleted_runtime", "new_unmanaged",
                "pending_mod_collision", "blocked", "protected",
            )
        )
        prefix = {
            LOAD_ORDER_REGISTRY: "Registry",
            FRAMEWORKS_PLUGINS: "Frameworks",
            USER_CONFIGS: "Configs",
        }.get(domain, domain)
        text = f"{prefix}: {format_int(count)} drift"
        if blocked:
            text = f"{prefix}: {format_int(count)} blocked"
        if domain == LOAD_ORDER_REGISTRY:
            tooltip = "archive/pc/mod/modlist.txt and modded r6/cache can change at runtime. Default is Overwrite and copy mode."
        elif domain == USER_CONFIGS:
            tooltip = "INI/TOML/JSON/SQLite state. Copy entries are isolated. Hardlinked configs need a decision."
        else:
            tooltip = "CET, RED4ext, Redscript, TweakXL, ArchiveXL paths. Redeploy will replace or keep each per row."
    return DomainBadge(domain=domain, text=text, count=count, blocked=blocked, tooltip=tooltip)


def build_domain_badges(rows: Sequence[Any]) -> Tuple[DomainBadge, ...]:
    return tuple(_badge_for_domain(domain, rows) for domain in DOMAINS)


def _format_count_map(title: str, data: Any, singular: str = "source") -> List[str]:
    mapping = _safe_dict(data)
    if not mapping:
        return []
    lines = [f"{title}:"]
    for name in sorted(mapping):
        item = mapping[name]
        if isinstance(item, dict):
            count = int(item.get("count", 0) or 0)
            byte_count = int(item.get("bytes", 0) or 0)
            lines.append(f"  {name}: {format_int(count)} files ({format_bytes(byte_count)})")
        else:
            lines.append(f"  {name}: {format_int(item)}")
    return lines


def _format_simple_counts(title: str, data: Any) -> List[str]:
    mapping = _safe_dict(data)
    if not mapping:
        return []
    lines = [f"{title}:"]
    for name in sorted(mapping):
        lines.append(f"  {name}: {format_int(mapping[name])}")
    return lines


def _entry_path(key: str, info: Any) -> str:
    if isinstance(info, dict):
        return str(info.get("preferredPath") or info.get("preferred_path") or key)
    return str(key)


def _plan_entries(plan: Dict[str, Any]) -> Dict[str, Any]:
    return _safe_dict(plan.get("entries"))


def _plan_backups(plan: Dict[str, Any]) -> Dict[str, Any]:
    return _safe_dict(plan.get("backups"))


def _plan_generated(plan: Dict[str, Any]) -> Dict[str, Any]:
    return _safe_dict(plan.get("generated"))


def _plan_details(
    plan: Dict[str, Any],
    profile_name: str,
    game_root: Any,
    state: str,
    dry_run: bool,
) -> str:
    stats = _safe_dict(plan.get("stats"))
    entries = _plan_entries(plan)
    backups = _plan_backups(plan)
    generated = _plan_generated(plan)
    blockers = [str(item) for item in _safe_list(plan.get("blockers"))]
    skipped_identical = [str(item) for item in _safe_list(plan.get("skipped_identical"))]
    lines: List[str] = [
        "Dry Run Plan Details" if dry_run else "Deployment Plan Details",
        f"Profile: {profile_name}",
        f"Game root: {game_root}",
        f"Current state: {state}",
        "",
        f"Winning paths: {format_int(stats.get('winning_paths', len(entries)))}",
        f"Total source size: {format_bytes(stats.get('total_bytes', 0))}",
        f"Hardlinks to create: {format_int(stats.get('hardlinks', 0))}",
        f"Copies to create: {format_int(stats.get('computed_copies', 0))}",
        f"Generated files: {format_int(stats.get('generated_count', len(generated)))}",
        f"Vanilla backups: {format_int(stats.get('backups', len(backups)))} ({format_bytes(stats.get('backup_bytes', 0))})",
        f"Overlap paths: {format_int(stats.get('conflicts', 0))}",
        f"Identical targets skipped: {format_int(stats.get('collisions_identical', 0))}",
        f"Already linked targets: {format_int(stats.get('already_linked', 0))}",
        f"Missing mod folders: {format_int(stats.get('missing_mods', 0))}",
        f"Scanned generated sources skipped: {format_int(stats.get('skipped_generated_sources', 0))}",
    ]
    mutable_lines = _format_count_map("Mutable file categories", stats.get("mutable"))
    if mutable_lines:
        lines.extend(["", *mutable_lines])
    filtered_lines = _format_simple_counts("Filtered sources", stats.get("filtered"))
    if filtered_lines:
        lines.extend(["", *filtered_lines])
    scan_failures = _safe_dict(stats.get("scan_failures"))
    if scan_failures:
        lines.append("")
        lines.append("Scan failures:")
        for mod_name in sorted(scan_failures):
            for failure in _safe_list(scan_failures[mod_name]):
                lines.append(f"  {mod_name}: {failure}")
    if blockers:
        lines.extend(["", "Blockers:"])
        lines.extend(f"  {item}" for item in blockers)
    if backups:
        lines.extend(["", f"Vanilla backup targets ({format_int(len(backups))}):"])
        for key in backups:
            info = _safe_dict(backups[key])
            target = _entry_path(key, info)
            backup_path = str(info.get("backupPath") or f"backups/{key}")
            lines.append(f"  {target} -> {backup_path}")
    if generated:
        lines.extend(["", f"Generated outputs ({format_int(len(generated))}):"])
        for key in generated:
            info = _safe_dict(generated[key])
            lines.append(
                f"  {_entry_path(key, info)} ({format_bytes(info.get('size', 0))}, "
                f"sha256 {str(info.get('sha256', ''))[:12]})"
            )
    lines.extend(["", f"Deploy paths ({format_int(len(entries))}):"])
    for key in entries:
        info = _safe_dict(entries[key])
        target = _entry_path(key, info)
        source = str(info.get("source", ""))
        lines.append(f"  {target} <- {source} [{info.get('method', 'hardlink')}]")
    lines.extend(_modlist_detail_lines(plan.get("modlist")))
    if skipped_identical:
        lines.extend(["", f"Identical targets skipped ({format_int(len(skipped_identical))}):"])
        for key in skipped_identical:
            lines.append(f"  {key}")
    return "\n".join(lines)


def build_deploy_preview(
    plan: Dict[str, Any],
    profile_name: str,
    game_root: Any,
    state: str = "Clean",
    dry_run: bool = False,
) -> PreviewModel:
    plan = _safe_dict(plan)
    stats = _safe_dict(plan.get("stats"))
    entries = _plan_entries(plan)
    backups = _plan_backups(plan)
    generated = _plan_generated(plan)
    blockers = [str(item) for item in _safe_list(plan.get("blockers"))]

    real_mods = int(stats.get("real_mods", 0) or 0)
    separators = int(stats.get("separators", 0) or 0)
    hardlinks = int(stats.get("hardlinks", len(entries)) or 0)
    copies_planned = int(stats.get("computed_copies", 0) or 0)
    fallback_planned = int(stats.get("fallback_copies", 0) or 0)
    backups_count = int(stats.get("backups", len(backups)) or 0)
    backup_bytes = int(stats.get("backup_bytes", 0) or 0)
    generated_count = int(stats.get("generated_count", len(generated)) or 0)
    conflicts = int(stats.get("conflicts", 0) or 0)
    identical = int(stats.get("collisions_identical", 0) or 0)
    overlap_backups = int(stats.get("collisions_backup", 0) or 0)
    missing_mods = int(stats.get("missing_mods", 0) or 0)
    scan_failures = _safe_dict(stats.get("scan_failures"))
    generated_names = sorted(Path(str(key)).name for key in generated)
    generated_text = format_int(generated_count)
    if generated_names:
        generated_text += " (" + ", ".join(generated_names) + ")"
    modlist = _safe_dict(plan.get("modlist"))
    modlist_source = str(modlist.get("display") or modlist.get("source") or "auto-generated")

    if fallback_planned:
        fallback_text = f"{format_int(fallback_planned)} planned copies"
    else:
        fallback_text = "0 planned. Copies are created only if a hardlink fails"

    rows = (
        ("Profile", str(profile_name)),
        ("State", str(state)),
        ("Game root", str(game_root)),
        ("Archive modlist source", modlist_source),
        ("Active mods", f"{format_int(real_mods)} real mods, {format_int(separators)} separators"),
        ("Winning paths", format_int(stats.get("winning_paths", len(entries)))),
        ("Hardlinks to create", format_int(hardlinks)),
        ("Copies to create", format_int(copies_planned)),
        ("Fallback copies", fallback_text),
        ("Vanilla files to back up", f"{format_int(backups_count)} ({format_bytes(backup_bytes)})"),
        ("Generated files", generated_text),
        ("Conflict summary", (
            f"{_count_phrase(conflicts, 'overlapping path')} resolved by priority. "
            f"{_count_phrase(identical, 'identical target')} skipped. "
            f"{_count_phrase(overlap_backups, 'vanilla backup')} from overlaps"
        )),
    )

    warnings: List[str] = []
    warnings.extend(f"Blocked: {item}" for item in blockers)
    warnings.extend(_modlist_warnings(modlist))
    if missing_mods:
        warnings.append(f"{format_int(missing_mods)} active mod folder(s) are missing. See details.")
    if scan_failures:
        warnings.append("Some mod folders could not be fully scanned. See details.")
    if state in ("Deployed", "Dirty"):
        warnings.append("An existing deployment is present. Deploy will restore it before deploying again.")
    if state in ("Interrupted", "Restoring"):
        warnings.append("The previous operation is incomplete. Restore before deploying again.")

    title = "Dry Run Preview" if dry_run else "Deploy Preview"
    subtitle = (
        "Read-only preview. Nothing has been written to the game root."
        if dry_run
        else "Review the deployment plan before writing hardlinks into the game root."
    )
    confirm_label = "Proceed to Deploy" if dry_run else "Deploy"
    unclean = any(item.startswith("Unclean baseline:") for item in blockers)
    if blockers or state in ("Interrupted", "Restoring"):
        can_confirm = False
    else:
        can_confirm = True

    deploy_rows: List[DeployRowModel] = []
    for key in sorted(entries):
        info = _safe_dict(entries[key])
        method = str(info.get("method") or "hardlink").lower()
        deploy_rows.append(DeployRowModel(
            key=str(key),
            path=_entry_path(key, info),
            mod=str(info.get("mod") or info.get("owner") or "Mods"),
            size=info.get("size") if isinstance(info.get("size"), int) else None,
            deploy_action="Copy" if method == "copy" else "Hardlink",
        ))
    for key in sorted(backups):
        info = _safe_dict(backups[key])
        deploy_rows.append(DeployRowModel(
            key=str(key),
            path=_entry_path(key, info),
            mod=str(info.get("mod") or info.get("owner") or "Vanilla"),
            size=info.get("size") if isinstance(info.get("size"), int) else None,
            deploy_action="Back up",
        ))
    for key in sorted(generated):
        info = _safe_dict(generated[key])
        origin = str(info.get("origin") or "").lower()
        if origin in ("", "generated"):
            action = "Generate"
            mod = str(info.get("originMod") or info.get("mod") or "Generated")
        else:
            action = "Copy"
            mod = str(info.get("originMod") or info.get("mod")
                      or ("Overwrite" if origin == "overwrite" else "Generated"))
        deploy_rows.append(DeployRowModel(
            key=str(key),
            path=_entry_path(key, info),
            mod=mod,
            size=info.get("size") if isinstance(info.get("size"), int) else None,
            deploy_action=action,
        ))
    deploy_counts = (
        ("files", len(entries)),
        ("hardlinks", hardlinks),
        ("copies", copies_planned),
        ("backups", backups_count),
        ("generated", generated_count),
        ("blocked", len(blockers)),
    )
    return PreviewModel(
        title=title,
        subtitle=subtitle,
        rows=rows,
        warnings=tuple(warnings),
        details=_plan_details(plan, profile_name, game_root, state, dry_run),
        confirm_label=confirm_label,
        can_confirm=can_confirm,
        mode="dry_run" if dry_run else "deploy",
        deploy_rows=tuple(deploy_rows),
        deploy_counts=deploy_counts,
        offer_cleanup=bool(unclean and not dry_run),
    )


def build_dry_run_preview(
    plan: Dict[str, Any],
    profile_name: str,
    game_root: Any,
    state: str = "Clean",
) -> PreviewModel:
    return build_deploy_preview(plan, profile_name, game_root, state, dry_run=True)


def _restore_details(
    data: Dict[str, Any],
    profile_name: str,
    game_root: Any,
    state: str,
) -> str:
    entries = _safe_dict(data.get("entries"))
    backups = _safe_dict(data.get("backups"))
    generated = _safe_dict(data.get("generated"))
    lines: List[str] = [
        "Restore Plan Details",
        f"Profile: {profile_name}",
        f"Game root: {game_root}",
        f"Current state: {state}",
        "",
        f"Deployed files to remove: {format_int(len(entries))}",
        f"Vanilla backups to restore: {format_int(len(backups))}",
        f"Generated files to remove: {format_int(len(generated))}",
        "Harvest behavior: files absent from clean_baseline.json and manifest.json are moved to overwrite/ with collision safety.",
    ]
    lines.extend(["", f"Deployed paths to remove ({format_int(len(entries))}):"])
    for key in entries:
        info = _safe_dict(entries[key])
        lines.append(f"  {_entry_path(key, info)}")
    lines.extend(["", f"Vanilla backups to restore ({format_int(len(backups))}):"])
    for key in backups:
        info = _safe_dict(backups[key])
        lines.append(f"  {_entry_path(key, info)}")
    lines.extend(["", f"Generated files to remove ({format_int(len(generated))}):"])
    for key in generated:
        info = _safe_dict(generated[key])
        lines.append(f"  {_entry_path(key, info)}")
    return "\n".join(lines)


def _restore_key(value: Any) -> str:
    return str(value or "").replace("\\", "/").strip("/").lower()


def _restore_item_key(item: Any) -> str:
    if isinstance(item, dict):
        for name in ("key", "rel", "path", "preferredPath"):
            if item.get(name):
                return str(item.get(name))
        return ""
    return str(item or "")


def _restore_section(data: Dict[str, Any], name: str) -> Dict[str, Tuple[str, Dict[str, Any]]]:
    return {
        _restore_key(key): (str(key), _safe_dict(info))
        for key, info in _safe_dict(data.get(name)).items()
    }


def _restore_real_size(game_root: Any, path: str, info: Any) -> Optional[int]:
    try:
        return int(os.stat(str(Path(str(game_root)) / str(path))).st_size)
    except OSError:
        pass
    for key in ("targetSize", "size"):
        value = info.get(key) if isinstance(info, dict) else None
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return None


def _restore_row_dict(
    key: str,
    path: str,
    status: str,
    owner: str = "Unmanaged",
    method: str = "hardlink",
    staging: str = "",
    baseline: bool = False,
    backup: str = "missing",
    **extra: Any,
) -> Dict[str, Any]:
    row: Dict[str, Any] = {
        "key": _restore_key(key),
        "path": path or key,
        "mod": owner,
        "owner": owner,
        "status": status,
        "method": method,
        "stagingPath": staging,
        "staging_path": staging,
        "baseline": baseline,
        "backup": backup,
        "reviewMode": "restore",
    }
    row.update(extra)
    info = classify_row(row)
    row["domain"] = extra.get("domain") or info["domain"]
    if row.get("domain") == LOGS_EPHEMERAL:
        row["ephemeral"] = True
        if row["status"] in ("new_unmanaged", "ephemeral"):
            row["status"] = "ephemeral"
    if not row.get("proof"):
        current = row["status"]
        if row.get("generated"):
            row["proof"] = "GEN · modlist"
        elif current == "new_unmanaged":
            row["proof"] = "NEW · untracked"
        elif current == "ephemeral":
            row["proof"] = "EPH · noise"
        elif current == "deleted_runtime":
            row["proof"] = "DEL · missing"
        elif current == "overwrite_conflict":
            row["proof"] = "CF · overwrite"
        else:
            row["proof"] = proof_token(row)
    row["tooltip"] = row_tooltip(row, mode="restore")
    return row


def build_restore_preview(
    plan: Optional[Dict[str, Any]],
    profile_name: str,
    game_root: Any,
    state: str = "Clean",
    manifest: Optional[Dict[str, Any]] = None,
) -> PreviewModel:
    if (not isinstance(plan, dict) or not plan
            or plan.get("sweep_skipped") == "not-deployed"):
        return PreviewModel(
            title="Restore Preview",
            subtitle="Nothing is deployed for this profile.",
            rows=(
                ("Profile", str(profile_name)),
                ("State", str(state)),
                ("Game root", str(game_root)),
            ),
            warnings=(),
            details="",
            confirm_label=None,
            can_confirm=False,
            mode="restore",
        )

    if manifest is None and "planned_remove" not in plan and any(
        name in plan for name in ("entries", "backups", "generated")
    ):
        manifest = plan
        plan = {
            "state": state,
            "planned_remove": list(_safe_dict(manifest.get("entries"))) + list(_safe_dict(manifest.get("generated"))),
            "planned_restore": list(_safe_dict(manifest.get("backups"))),
            "planned_capture": [],
            "protected_blocked": [],
            "identity_conflicts": [],
            "overwrite_conflicts": [],
            "sweep_skipped": None,
            "baselineStale": None,
            "ignored_noise": [],
            "missing_entries": [],
            "protected_basegame_deletions": 0,
        }
    manifest_data = manifest if isinstance(manifest, dict) else {}
    entry_map = _restore_section(manifest_data, "entries")
    backup_map = _restore_section(manifest_data, "backups")
    generated_map = _restore_section(manifest_data, "generated")

    models: List[ExternalRowModel] = []
    seen: set = set()

    def add(model: ExternalRowModel) -> None:
        key = _restore_key(model.key)
        if not key or key in seen:
            return
        seen.add(key)
        models.append(model)

    def add_row(key: str, path: str, status: str, **kwargs: Any) -> None:
        if "size" not in kwargs:
            norm = _restore_key(key)
            entry = entry_map.get(norm) or generated_map.get(norm) or backup_map.get(norm)
            info = entry[1] if isinstance(entry, tuple) and len(entry) == 2 else entry
            kwargs["size"] = _restore_real_size(game_root, path, info)
        row = _restore_row_dict(key, path, status, **kwargs)
        add(_external_row_model(row))

    for item in _safe_list(plan.get("protected_blocked")):
        raw = _restore_item_key(item)
        if not raw:
            continue
        norm = _restore_key(raw)
        actual, info = entry_map.get(norm) or generated_map.get(norm) or (raw, {})
        add_row(
            actual, str(info.get("preferredPath") or raw),
            "blocked",
            owner=str(info.get("mod") or info.get("owner") or "Unmanaged"),
            method=str(info.get("method") or "hardlink").lower(),
            staging=str(info.get("source") or info.get("stagingPath") or ""),
            baseline=True,
            backup="missing",
            blocked=True,
            blockedReason="missing or corrupt vanilla backup",
            proof="BLK · no backup",
        )

    for item in _safe_list(plan.get("identity_conflicts")):
        raw = _restore_item_key(item)
        if not raw or _restore_key(raw) in seen:
            continue
        norm = _restore_key(raw)
        actual, info = entry_map.get(norm) or generated_map.get(norm) or (raw, {})
        in_backups = norm in backup_map
        add_row(
            actual, str(info.get("preferredPath") or raw),
            "blocked",
            owner=str(info.get("mod") or info.get("owner") or "Unmanaged"),
            method=str(info.get("method") or "hardlink").lower(),
            staging=str(info.get("source") or info.get("stagingPath") or ""),
            baseline=in_backups,
            backup="ok" if in_backups else "missing",
            blocked=True,
            blockedReason="ownership mismatch or target is not a regular file",
            proof="BLK · mismatch",
        )

    for item in _safe_list(plan.get("overwrite_conflicts")):
        raw = _restore_item_key(item)
        if not raw or _restore_key(raw) in seen:
            continue
        norm = _restore_key(raw)
        actual, info = entry_map.get(norm) or generated_map.get(norm) or (raw, {})
        path = str(info.get("preferredPath") or raw)
        existing = ""
        incoming = ""
        if isinstance(item, dict):
            existing = str(item.get("overwritePath") or item.get("overwrite_path") or "")
            incoming = str(item.get("incomingPath") or item.get("incoming_path") or "")
        existing = existing or f"overwrite/{path.replace(chr(92), '/')}"
        incoming = incoming or str(Path(str(game_root)) / path)
        in_backups = norm in backup_map
        add_row(
            actual, path,
            "overwrite_conflict",
            owner=str(info.get("mod") or info.get("owner") or "Unmanaged"),
            method=str(info.get("method") or "hardlink").lower(),
            staging=str(info.get("source") or info.get("stagingPath") or ""),
            baseline=in_backups,
            backup="ok" if in_backups else "missing",
            overwritePath=existing,
            incomingPath=incoming,
            proof="CF · overwrite",
        )

    for item in _safe_list(plan.get("planned_capture")):
        raw = _restore_item_key(item)
        if not raw or _restore_key(raw) in seen:
            continue
        norm = _restore_key(raw)
        entry = entry_map.get(norm)
        if entry:
            actual, info = entry
            method = str(info.get("method") or "hardlink").lower()
            status = "runtime_modified" if method == "copy" else "refchange"
            in_backups = norm in backup_map
            add_row(
                actual, str(info.get("preferredPath") or actual),
                status,
                owner=str(info.get("mod") or info.get("owner") or "Unmanaged"),
                method=method,
                staging=str(info.get("source") or info.get("stagingPath") or ""),
                baseline=in_backups,
                backup="ok" if in_backups else "missing",
                proof="MOD · copy changed" if method == "copy" else "HL · broken",
            )
            continue
        generated = generated_map.get(norm)
        if generated:
            actual, info = generated
            add_row(
                actual, str(info.get("preferredPath") or actual),
                "runtime_modified",
                owner="Generated",
                method="copy",
                staging="",
                baseline=False,
                backup="missing",
                generated=True,
                proof="GEN · modlist",
            )
            continue
        add_row(
            raw, raw.replace("\\", "/"),
            "new_unmanaged",
            owner="Unmanaged",
            method="hardlink",
            staging="",
            baseline=False,
            backup="missing",
            proof="NEW · untracked",
        )

    for item in _safe_list(plan.get("missing_entries")):
        raw = _restore_item_key(item)
        if not raw or _restore_key(raw) in seen:
            continue
        norm = _restore_key(raw)
        actual, info = entry_map.get(norm) or (raw, {})
        in_backups = norm in backup_map
        add_row(
            actual, str(info.get("preferredPath") or raw),
            "deleted_runtime",
            owner=str(info.get("mod") or info.get("owner") or "Unmanaged"),
            method=str(info.get("method") or "hardlink").lower(),
            staging=str(info.get("source") or info.get("stagingPath") or ""),
            baseline=in_backups,
            backup="ok" if in_backups else "missing",
            informational=True,
            readOnly=True,
            proof="DEL · missing",
        )

    for item in _safe_list(plan.get("ignored_noise")):
        raw = _restore_item_key(item)
        if not raw or _restore_key(raw) in seen:
            continue
        add_row(
            raw, raw.replace("\\", "/"),
            "ephemeral",
            owner="Unmanaged",
            method="hardlink",
            staging="",
            baseline=False,
            backup="missing",
            domain=LOGS_EPHEMERAL,
            ephemeral=True,
            proof="EPH · noise",
        )

    models.sort(key=lambda model: (
        {
            "blocked": 0,
            "overwrite_conflict": 1,
            "runtime_modified": 2,
            "refchange": 2,
            "both_changed": 2,
            "srcdeleted": 2,
            "new_unmanaged": 3,
            "ephemeral": 4,
            "deleted_runtime": 5,
        }.get(model.status, 9),
        model.key,
    ))

    planned_remove = [_restore_item_key(item) for item in _safe_list(plan.get("planned_remove"))]
    generated_remove = sum(1 for item in planned_remove if _restore_key(item) in generated_map)
    deployed_remove = len(planned_remove) - generated_remove
    planned_restore = len(_safe_list(plan.get("planned_restore")))
    protected = int(plan.get("protected_basegame_deletions") or 0)
    rows = (
        ("Profile", str(profile_name)),
        ("State", str(state)),
        ("Game root", str(game_root)),
        ("Deployed files to remove", format_int(deployed_remove)),
        ("Vanilla backups to restore", format_int(planned_restore)),
        ("Generated files to remove", format_int(generated_remove)),
        ("New runtime files", "Move to overwrite/ once (relink_after_capture off)"),
        ("Identity check", "Blocked rows are read-only. Move to Overwrite is the changed-file default"),
        ("Protected basegame deletions", format_int(protected)),
    )
    warnings: List[str] = []
    if state == "Interrupted":
        warnings.append("The previous operation did not complete. Restore will use the journal or manifest to recover.")
    if state == "Dirty":
        warnings.append("Profile files or the game executable changed after deployment. Review the preview before restoring.")
    subtitle = "Restore returns the game root to Clean and moves captured new files to overwrite/ once."
    sweep_skipped = plan.get("sweep_skipped")
    if sweep_skipped:
        if sweep_skipped == "baseline-stale":
            stale = plan.get("baselineStale")
            notice = "Runtime capture is skipped: clean baseline is stale"
            notice = f"{notice} ({stale})." if stale else f"{notice}."
        elif sweep_skipped == "baseline-missing":
            notice = "Runtime capture is skipped: clean baseline is missing."
        else:
            notice = f"Runtime capture is skipped ({sweep_skipped})."
        subtitle = f"{subtitle} {notice}"
        warnings.append(notice)
    return PreviewModel(
        title="Restore Review",
        subtitle=subtitle,
        rows=rows,
        warnings=tuple(warnings),
        details=_restore_details(manifest_data, profile_name, game_root, state),
        confirm_label="Restore",
        can_confirm=protected == 0,
        mode="restore",
        review=ExternalReviewModel(
            rows=tuple(models),
            groups=_external_groups(models),
            title="Restore Exceptions",
        ),
        badges=build_domain_badges(models),
        restore_counts=(("remove", len(planned_remove)), ("restore", planned_restore), ("protected", protected)),
    )


def _external_row_model(row: Dict[str, Any]) -> ExternalRowModel:
    from .review_state import STATUS_LABELS

    status = str(row.get("status", ""))
    info = classify_row(row)
    old_entry = row.get("_oldEntry") or {}
    method = str(row.get("method") or old_entry.get("method") or "").lower()
    mutable_rule = row.get("mutableRule") or row.get("mutableClass")
    if not method:
        method = "copy" if mutable_rule else "hardlink"
    st_nlink = row.get("st_nlink", row.get("nlinkAfterDeploy", old_entry.get("nlinkAfterDeploy")))
    st_ino = row.get("st_ino", row.get("inode", old_entry.get("inode")))
    st_dev = row.get("st_dev", row.get("dev", old_entry.get("dev")))
    deploy_nlink = old_entry.get("nlinkAfterDeploy")
    if deploy_nlink is None:
        deploy_nlink = row.get("deployNlink", row.get("nlinkAfterDeploy"))
    live_nlink = row.get("st_nlink")
    if status == "deleted_runtime":
        live_nlink = 0
    backup = row.get("backup")
    if backup is None:
        backup = "missing"
    normalized = dict(row)
    normalized.update({
        "domain": info["domain"],
        "frameworkTag": info["frameworkTag"],
        "baseline": bool(row.get("baseline")) or bool(info["baseline"]),
        "method": method,
        "mutableRule": mutable_rule,
        "backup": backup,
        "st_nlink": st_nlink,
        "st_ino": st_ino,
        "st_dev": st_dev,
        "deploy_nlink": deploy_nlink,
        "live_nlink": live_nlink,
    })
    return ExternalRowModel(
        key=str(row.get("key", "")),
        path=str(row.get("path", "")),
        mod=str(row.get("mod", "")),
        status=status,
        status_label=STATUS_LABELS.get(status, status),
        staging_path=str(row.get("stagingPath", "")),
        staging_mod=row.get("stagingMod"),
        staging_size=row.get("stagingSize"),
        staging_mtime_ns=row.get("stagingMtimeNs"),
        game_size=row.get("gameSize"),
        game_mtime_ns=row.get("gameMtimeNs"),
        diff=str(row.get("diff") or ""),
        diff_note=str(row.get("diffNote") or ""),
        fallback_warnings=tuple(str(x) for x in _safe_list(row.get("fallbackWarnings"))),
        in_mod_folder=bool(row.get("stagingInModFolder")),
        matched_rule=row.get("matchedRule"),
        default_action=(row.get("ruleDefaultAction") if row.get("matchedRule") else _row_default_action(row)),
        domain=info["domain"],
        framework_tag=info["frameworkTag"],
        proof=str(row.get("proof") or proof_token(normalized)),
        tooltip=str(row.get("tooltip") or row_tooltip(normalized, str(row.get("reviewMode") or "redeploy"))),
        baseline=bool(row.get("baseline")) or bool(info["baseline"]),
        backup=str(backup) if not isinstance(backup, bool) else ("ok" if backup else "missing"),
        method=method,
        st_ino=st_ino,
        st_dev=st_dev,
        st_nlink=st_nlink,
        deploy_nlink=deploy_nlink,
        live_nlink=live_nlink,
        sha256=row.get("targetSha256") or row.get("sha256"),
        mutable_rule=mutable_rule,
        source=str(row.get("stagingPath") or row.get("staging_path") or ""),
        owner=str(row.get("mod") or row.get("owner") or "Unmanaged"),
        legacy_keep_mapped=bool(row.get("legacyKeepMapped")),
        blocked=bool(row.get("blocked") or status in ("pending_mod_collision", "blocked", "protected")),
        ephemeral=bool(row.get("ephemeral") or info["domain"] == LOGS_EPHEMERAL),
        informational=bool(row.get("informational")),
        read_only=bool(row.get("readOnly") or row.get("read_only")),
        generated=bool(row.get("generated")),
        overwrite_path=str(row.get("overwritePath") or row.get("overwrite_path") or ""),
        incoming_path=str(row.get("incomingPath") or row.get("incoming_path") or ""),
        blocked_reason=str(row.get("blockedReason") or row.get("blocked_reason") or ""),
        size=row.get("size") if isinstance(row.get("size"), int) and not isinstance(row.get("size"), bool) else None,
    )


def _external_groups(models: Sequence[ExternalRowModel]) -> Tuple[ExternalGroupModel, ...]:
    from .review_state import STATUS_LABELS

    buckets: Dict[Tuple[str, str], List[ExternalRowModel]] = {}
    for model in models:
        suffix = Path(model.path).suffix.lower()
        buckets.setdefault((model.status, suffix), []).append(model)
    groups = []
    for (status, suffix), rows in sorted(buckets.items()):
        if suffix and len(rows) > 1:
            label = f"{format_int(len(rows))} x *{suffix}"
        elif len(rows) == 1:
            label = rows[0].path
        else:
            label = f"{format_int(len(rows))} files"
        groups.append(ExternalGroupModel(
            label=f"{label} - {STATUS_LABELS.get(status, status)}",
            status=status,
            keys=tuple(row.key for row in rows),
        ))
    return tuple(groups)


def _external_details_lines(models: Sequence[ExternalRowModel]) -> List[str]:
    if not models:
        return []
    lines = ["", f"External Changes ({format_int(len(models))}):"]
    for model in models:
        lines.append(f"  {model.path} [{model.status_label}] mod={model.mod}")
        lines.append(
            f"    staged: {format_int(model.staging_size)} bytes @ {_format_mtime(model.staging_mtime_ns)}"
        )
        if model.game_size is not None:
            lines.append(
                f"    game:   {format_int(model.game_size)} bytes @ {_format_mtime(model.game_mtime_ns)}"
            )
        else:
            lines.append("    game:   absent")
        if model.matched_rule:
            lines.append(f"    Rule: {model.matched_rule} (default {model.default_action})")
        for warning in model.fallback_warnings:
            lines.append(f"    Fallback warning: {warning}")
        if model.diff:
            lines.append("    Diff:")
            lines.extend(f"      {line.rstrip()}" for line in model.diff.splitlines())
        elif model.diff_note:
            lines.append(f"    Diff: {model.diff_note}")
    return lines


def _row_default_action(row):
    from .review_state import default_action

    return default_action(row)


def build_reconcile_preview(
    plan: Dict[str, Any],
    profile_name: str,
    game_root: Any,
    state: str = "Deployed",
    rules: Optional[Sequence[Dict[str, Any]]] = None,
) -> PreviewModel:
    plan = _safe_dict(plan)
    counts = _safe_dict(plan.get("counts"))
    external_counts = _safe_dict(plan.get("externalCounts"))
    raw_input = list(_safe_list(plan.get("external"))) + list(_safe_list(plan.get("unmanaged")))
    raw_rows = apply_rules(raw_input, list(rules or []))
    models = tuple(_external_row_model(row) for row in raw_rows if isinstance(row, dict))
    review = ExternalReviewModel(rows=models, groups=_external_groups(models))
    badges = build_domain_badges(models)
    modlist = _safe_dict(plan.get("modlist"))
    modlist_source = str(modlist.get("display") or modlist.get("source") or "none")
    ext_summary = (
        f"{format_int(external_counts.get('runtime_modified', 0))} Runtime modified, "
        f"{format_int(external_counts.get('refchange', 0))} Broken hardlink, "
        f"{format_int(external_counts.get('both_changed', 0))} Both changed, "
        f"{format_int(external_counts.get('deleted_runtime', 0))} Deleted at runtime, "
        f"{format_int(external_counts.get('srcdeleted', 0))} Staging source missing"
    )
    rows = (
        ("Profile", str(profile_name)),
        ("State", str(state)),
        ("Game root", str(game_root)),
        ("Archive modlist source", modlist_source),
        ("Adds", format_int(counts.get("adds", 0))),
        ("Replaces", format_int(counts.get("replaces", 0))),
        ("Repairs", format_int(counts.get("repairs", 0))),
        ("Removes", format_int(counts.get("removes", 0))),
        ("Migrations to copy", format_int(counts.get("migrations", 0))),
        ("No-op", format_int(counts.get("noops", 0))),
        ("Overwrite copy syncs", format_int(counts.get("overwriteSyncs", 0))),
        ("Archive modlist changed", "yes" if plan.get("generatedChanged") else "no"),
        ("External changes", f"{format_int(len(models))} ({ext_summary})"),
    )
    warnings: List[str] = []
    warnings.extend(_modlist_warnings(modlist))
    if models:
        warnings.append(
            f"{format_int(len(models))} external change(s) have prefilled defaults. Review before Apply / Redeploy."
        )
    if plan.get("generatedChanged"):
        warnings.append("Archive modlist content changed and will be updated on Apply.")
    lines = [
        "Redeploy Review Details",
        f"Profile: {profile_name}",
        f"Game root: {game_root}",
        f"State: {state}",
        f"Archive modlist source: {modlist_source}",
        f"Adds: {format_int(counts.get('adds', 0))}",
        f"Replaces: {format_int(counts.get('replaces', 0))}",
        f"Repairs: {format_int(counts.get('repairs', 0))}",
        f"Removes: {format_int(counts.get('removes', 0))}",
        f"Migrations to copy: {format_int(counts.get('migrations', 0))}",
        f"No-op: {format_int(counts.get('noops', 0))}",
        f"Archive modlist changed: {'yes' if plan.get('generatedChanged') else 'no'}",
    ]
    lines.extend(_modlist_detail_lines(modlist))
    lines.extend(_external_details_lines(models))
    return PreviewModel(
        title="Redeploy Review",
        subtitle="Review pending file changes and resolve every External Changes row before applying.",
        rows=rows,
        warnings=tuple(warnings),
        details="\n".join(lines),
        confirm_label="Apply / Redeploy",
        can_confirm=True,
        mode="reconcile",
        review=review,
        badges=badges,
    )


def build_cleanup_preview(check: Any, profile_name: str, game_root: Any,
                          state: str = "Clean") -> PreviewModel:
    info = check if isinstance(check, dict) else {}
    unclean = list(info.get("unclean") or ())
    kept = list(info.get("kept") or ())
    verify = list(info.get("verify") or ())
    stale = str(info.get("stale") or "")
    enabled = bool(info.get("cleanupEnabled"))

    rows: List[CleanupRowModel] = []
    for status, source, owner in (
        ("unclean", unclean, "Unmanaged"),
        ("kept", kept, "Unmanaged"),
        ("verify", verify, "Game files"),
    ):
        for raw in source:
            key = str(raw.get("key") or raw.get("path") or "").replace("\\", "/").strip("/").casefold()
            rows.append(CleanupRowModel(
                key=key, path=str(raw.get("path") or key), mod=owner,
                status=status, size=raw.get("size"), reason=str(raw.get("reason") or ""),
            ))
    priority = {"unclean": 0, "kept": 1, "verify": 2}
    rows.sort(key=lambda row: (priority.get(row.status, 3), row.key))

    subtitle = (
        f"{format_int(len(unclean))} unclean file(s), {format_int(len(kept))} kept, "
        f"{format_int(len(verify))} report-only."
    )
    warnings: List[str] = []
    if stale:
        warnings.append(f"Baseline stale: {stale}. Refresh Baseline before cleaning.")
    if state != "Clean":
        warnings.append(f"Clean-up needs state Clean. Current state is {state}.")
    if verify:
        warnings.append(
            f"{format_int(len(verify))} vanilla file(s) changed or missing. "
            "These rows are report-only. Verify the game files in Steam."
        )
    can_confirm = enabled and not stale and state == "Clean" and bool(unclean or kept)
    details = [
        "Clean-up Baseline Details",
        f"Profile: {profile_name or '(none)'}",
        f"Game root: {game_root}",
        f"State: {state}",
        f"Unclean files: {format_int(len(unclean))}",
        f"Kept files: {format_int(len(kept))}",
        f"Verify game files: {format_int(len(verify))}",
        "Default actions: kept files stay kept. Unclean files move to Overwrite.",
        "Delete is permanent and never a default. No deleted or replaced file is copied to reports.",
        "Move to Overwrite replaces an existing Overwrite file without a backup.",
    ]
    for label, source in (("Unclean", unclean), ("Kept", kept), ("Verify", verify)):
        if source:
            details.extend(["", f"{label} ({format_int(len(source))}):"])
            details.extend(f"  {item.get('path') or item.get('key')}" for item in source)
    return PreviewModel(
        title="Clean-up Baseline",
        subtitle=subtitle,
        rows=(
            ("State", state),
            ("Profile", profile_name or "(none)"),
            ("Overwrite", str(Path(str(game_root)) / "overwrite")),
            ("Unclean", format_int(len(unclean))),
            ("Kept", format_int(len(kept))),
            ("Verify game files", format_int(len(verify))),
        ),
        warnings=tuple(warnings),
        details="\n".join(details),
        confirm_label="Clean Up" if can_confirm else None,
        can_confirm=can_confirm,
        mode="cleanup",
        review=CleanupReviewModel(rows=tuple(rows)),
        badges=(),
    )


def _conflict_paths(lines: List[str], title: str, values: Iterable[Any]) -> None:
    items = [str(value) for value in values]
    if items:
        lines.extend(["", f"{title} ({format_int(len(items))}):"])
        lines.extend(f"  {item}" for item in items)


def build_result_summary(
    operation: str,
    result: Any,
    elapsed_seconds: Any,
    profile_name: str,
    game_root: Any,
    state_before: str = "",
    state_after: str = "",
) -> ResultModel:
    payload = _safe_dict(result)
    if operation == "reconcile":
        final_state = str(payload.get("state") or state_after or "Deployed")
        adds = int(payload.get("adds", 0) or 0)
        replaces = int(payload.get("replaces", 0) or 0)
        repairs = int(payload.get("repairs", 0) or 0)
        removes = int(payload.get("removes", 0) or 0)
        noops = int(payload.get("noops", 0) or 0)
        backups = int(payload.get("backups", 0) or 0)
        generated = int(payload.get("generated", 0) or 0)
        conflicts = _safe_list(payload.get("conflicts"))
        recovered = _safe_list(payload.get("recovered"))
        runtime_overwrites = int(payload.get("runtimeOverwrites", 0) or 0)
        runtime_reused = int(payload.get("runtimeReused", 0) or 0)
        runtime_kept = int(payload.get("runtimeKept", 0) or 0)
        runtime_mapped = int(payload.get("runtimeKeepMapped", 0) or 0)
        runtime_backups = int(payload.get("runtimeBackups", 0) or 0)
        unmanaged_moved = int(payload.get("unmanagedMoved", 0) or 0)
        unmanaged_deleted = int(payload.get("unmanagedDeleted", 0) or 0)
        unmanaged_ignored = int(payload.get("unmanagedIgnored", 0) or 0)
        unmanaged_failures = _safe_list(payload.get("unmanagedFailures"))
        fallback_warnings = _safe_list(payload.get("deletedFallbackWarnings"))
        modlist = _safe_dict(payload.get("modlist"))
        modlist_display = str(modlist.get("display") or modlist.get("source") or "")
        rows = (
            ("Operation", "Redeploy"),
            ("Result", final_state),
            ("Profile", str(profile_name)),
            ("Game root", str(game_root)),
            ("Archive modlist source", modlist_display or "unchanged"),
            ("Added", format_int(adds)),
            ("Replaced", format_int(replaces)),
            ("Repaired links", format_int(repairs)),
            ("Removed", format_int(removes)),
            ("No-op", format_int(noops)),
            ("New backups", format_int(backups)),
            ("Generated files", format_int(generated)),
            ("Runtime overwrites", format_int(runtime_overwrites)),
            ("Staged files reused", format_int(runtime_reused)),
            ("Kept deleted", format_int(runtime_kept)),
            ("Keep Deleted -> Overwrite (modified)", format_int(runtime_mapped)),
            ("Runtime backups", format_int(runtime_backups)),
            ("Conflicts", format_int(len(conflicts))),
            ("Elapsed", format_duration(elapsed_seconds)),
        )
        unmanaged_rows = []
        if unmanaged_moved:
            unmanaged_rows.append(("Unmanaged moved to Overwrite", format_int(unmanaged_moved)))
        if unmanaged_deleted:
            unmanaged_rows.append(("Unmanaged deleted", format_int(unmanaged_deleted)))
        if unmanaged_ignored:
            unmanaged_rows.append(("Unmanaged ignored", format_int(unmanaged_ignored)))
        rows = rows + tuple(unmanaged_rows)
        warnings: List[str] = []
        if conflicts:
            warnings.append(f"{format_int(len(conflicts))} file(s) could not be reconciled and were left in place.")
        if unmanaged_failures:
            warnings.append(f"{format_int(len(unmanaged_failures))} unmanaged file(s) could not be resolved and were left in place.")
        if fallback_warnings:
            warnings.append(f"{format_int(len(fallback_warnings))} fallback exposure warning(s) for kept-deleted files.")
        warnings.extend(_modlist_warnings(modlist))
        lines = [
            "Redeploy Result Details",
            f"State before: {state_before}",
            f"State after: {final_state}",
            f"Archive modlist source: {modlist_display or 'unchanged'}",
            f"Added: {format_int(adds)}",
            f"Replaced: {format_int(replaces)}",
            f"Repaired links: {format_int(repairs)}",
            f"Removed: {format_int(removes)}",
            f"No-op: {format_int(noops)}",
            f"New backups: {format_int(backups)}",
            f"Generated files: {format_int(generated)}",
            f"Runtime overwrites: {format_int(runtime_overwrites)}",
            f"Staged files reused: {format_int(runtime_reused)}",
            f"Kept deleted: {format_int(runtime_kept)}",
            f"Keep Deleted -> Overwrite (modified): {format_int(runtime_mapped)}",
            f"Runtime backups: {format_int(runtime_backups)}",
            f"Elapsed: {format_duration(elapsed_seconds)}",
        ]
        lines.extend(f"{label}: {value}" for label, value in unmanaged_rows)
        _conflict_paths(lines, "Conflicts", conflicts)
        _conflict_paths(lines, "Unmanaged failures", [
            f"{item.get('key')}: {item.get('error')}" if isinstance(item, dict) else str(item)
            for item in unmanaged_failures
        ])
        _conflict_paths(lines, "Recovered targets", recovered)
        _conflict_paths(lines, "Kept deleted fallback warnings",
                        [f"{item.get('key')}: {item.get('warning')}" if isinstance(item, dict) else str(item)
                         for item in fallback_warnings])
        return ResultModel(
            title="Redeploy Complete",
            subtitle="Only the files that differed from the deployed manifest were updated.",
            rows=rows,
            warnings=tuple(warnings),
            details="\n".join(lines),
        )
    if operation == "cleanup":
        moved_value = payload.get("moved", 0) or 0
        moved = moved_value if isinstance(moved_value, int) else len(moved_value)
        replaced = len(payload.get("replaced") or ())
        identical = len(payload.get("identicalRemoved") or ())
        deleted = len(payload.get("deleted") or ())
        kept = len(payload.get("kept") or ())
        blocked = len(payload.get("blocked") or ())
        failures = list(payload.get("failures") or ())
        rows = (
            ("Operation", "Clean-up Baseline"),
            ("Result", state_after or "Clean"),
            ("Profile", str(profile_name)),
            ("Game root", str(game_root)),
            ("Moved to Overwrite", format_int(moved)),
            ("Replaced in Overwrite", format_int(replaced)),
            ("Identical copies removed", format_int(identical)),
            ("Deleted permanently", format_int(deleted)),
            ("Kept", format_int(kept)),
            ("Blocked", format_int(blocked)),
            ("Failures", format_int(len(failures))),
            ("Baseline entries removed", format_int(payload.get("baselineRemoved", 0) or 0)),
            ("Empty folders pruned", format_int(payload.get("prunedDirs", 0) or 0)),
            ("Elapsed", format_duration(elapsed_seconds)),
        )
        warnings = []
        if failures:
            warnings.append(f"{format_int(len(failures))} file(s) failed cleanup and were left in place.")
        if blocked:
            warnings.append(f"{format_int(blocked)} file(s) were blocked by the engine and left in place.")
        lines = ["Clean-up Baseline Details"]
        lines.extend(f"{label}: {value}" for label, value in rows)
        _conflict_paths(lines, "Failures", [
            f"{item.get('key')}: {item.get('error')}" if isinstance(item, dict) else str(item)
            for item in failures
        ])
        _conflict_paths(lines, "Blocked", payload.get("blocked") or ())
        return ResultModel(
            title="Clean-up Baseline Complete",
            subtitle="Unclean files moved to Overwrite or deleted permanently. Kept files stay in place.",
            rows=rows,
            warnings=tuple(warnings),
            details="\n".join(lines),
        )
    operation_name = "deploy" if operation == "deploy" else "restore"
    if operation_name == "deploy":
        placed = int(payload.get("placed", 0) or 0)
        hardlinks = int(payload.get("hardlinks", 0) or 0)
        copies = int(payload.get("copies", 0) or 0)
        fallback = int(payload.get("fallback_copies", 0) or 0)
        backups = int(payload.get("backups", 0) or 0)
        generated = int(payload.get("generated", 0) or 0)
        final_state = str(payload.get("state") or state_after or "Deployed")
        modlist = _safe_dict(payload.get("modlist"))
        modlist_display = str(modlist.get("display") or modlist.get("source") or "")
        rows = (
            ("Operation", "Deploy"),
            ("Result", final_state),
            ("Profile", str(profile_name)),
            ("Game root", str(game_root)),
            ("Archive modlist source", modlist_display or "auto-generated"),
            ("Hardlinked", format_int(hardlinks)),
            ("Copied", format_int(copies)),
            ("Fallback copies", format_int(fallback)),
            ("Vanilla backups", format_int(backups)),
            ("Generated files", format_int(generated)),
            ("Total files placed", format_int(placed)),
            ("Elapsed", format_duration(elapsed_seconds)),
        )
        lines = [
            "Deploy Result Details",
            f"State before: {state_before}",
            f"State after: {final_state}",
            f"Archive modlist source: {modlist_display or 'auto-generated'}",
            f"Files placed: {format_int(placed)}",
            f"Hardlinked: {format_int(hardlinks)}",
            f"Copied: {format_int(copies)}",
            f"Fallback copies: {format_int(fallback)}",
            f"Vanilla backups: {format_int(backups)}",
            f"Generated files: {format_int(generated)}",
            f"Elapsed: {format_duration(elapsed_seconds)}",
        ]
        return ResultModel(
            title="Deploy Complete",
            subtitle="The active profile is deployed into the game root with hardlinks. Generated modlist.txt and OSError fallbacks are copies.",
            rows=rows,
            warnings=(),
            details="\n".join(lines),
        )

    final_state = str(payload.get("state") or state_after or "Clean")
    removed = int(payload.get("removed", 0) or 0)
    restored = int(payload.get("restored", 0) or 0)
    harvested = int(payload.get("harvested", 0) or 0)
    generated_removed = int(payload.get("generated_removed", 0) or 0)
    generated_saved = int(payload.get("generated_saved", 0) or 0)
    removed_dirs = int(payload.get("removed_dirs", 0) or 0)
    remaining_dirs = int(payload.get("remaining_dirs", 0) or 0)
    folder_cleanup_skipped = payload.get("folder_cleanup_skipped")
    ignored = int(payload.get("ignored", 0) or 0)
    whitelisted = int(payload.get("whitelisted", 0) or 0)
    identity_conflicts = _safe_list(payload.get("identity_conflicts"))
    overwrite_conflicts = _safe_list(payload.get("overwrite_conflicts"))
    retained_backups = _safe_list(payload.get("retained_backups"))
    harvest_skipped = bool(payload.get("harvest_skipped"))
    captured_runtime = _safe_list(payload.get("captured_runtime"))
    samefile_removed = _safe_list(payload.get("samefile_removed"))
    samefile_skipped = _safe_list(payload.get("samefile_skipped"))
    sweep_failures = _safe_list(payload.get("sweep_failures"))
    sweep_skipped = payload.get("sweep_skipped")
    runtime_replaced = _safe_list(payload.get("runtime_replaced"))
    rows = (
        ("Operation", "Restore"),
        ("Result", final_state),
        ("Profile", str(profile_name)),
        ("Game root", str(game_root)),
        ("Removed deployed files", format_int(removed)),
        ("Restored vanilla backups", format_int(restored)),
        ("Harvested to overwrite", format_int(harvested)),
        ("Runtime-replaced overwrite copies", format_int(len(runtime_replaced))),
        ("Generated files removed", format_int(generated_removed)),
        ("Generated files saved", format_int(generated_saved)),
        ("Empty folders removed", format_int(removed_dirs)),
        ("Folders left in place", format_int(remaining_dirs)),
        ("Same-file links cleared", format_int(len(samefile_removed))),
        ("Same-file links skipped", format_int(len(samefile_skipped))),
        ("Identity conflicts", format_int(len(identity_conflicts))),
        ("Overwrite conflicts", format_int(len(overwrite_conflicts))),
        ("Retained backups", format_int(len(retained_backups))),
        ("Protected basegame deletions", format_int(payload.get("protected_basegame_deletions", 0))),
        ("Elapsed", format_duration(elapsed_seconds)),
    )
    warnings: List[str] = []
    if identity_conflicts:
        warnings.append(f"{format_int(len(identity_conflicts))} changed file(s) were left in place.")
    if overwrite_conflicts:
        warnings.append(f"{format_int(len(overwrite_conflicts))} harvest conflict(s) were written to the recovery folder.")
    if retained_backups:
        warnings.append(f"{format_int(len(retained_backups))} vanilla backup(s) were retained because the target was occupied.")
    if harvest_skipped:
        reason = "baseline is missing or stale" if sweep_skipped else "cleanup sweep was skipped"
        warnings.append(
            f"Runtime cleanup sweep and folder cleanup were skipped because the {reason}."
        )
    elif folder_cleanup_skipped:
        warnings.append("Folder cleanup was skipped because the clean baseline is missing or stale.")
    if remaining_dirs:
        warnings.append(
            f"{format_int(remaining_dirs)} non-baseline folder(s) remain because they still "
            "contain files (such as ignored logs)."
        )
    if sweep_failures:
        warnings.append(f"{format_int(len(sweep_failures))} runtime file(s) could not be moved to overwrite.")
    if captured_runtime:
        warnings.append(f"{format_int(len(captured_runtime))} changed deployed target(s) were captured to overwrite/.")
    lines = [
        "Restore Result Details",
        f"State before: {state_before}",
        f"State after: {final_state}",
        f"Removed deployed files: {format_int(removed)}",
        f"Restored vanilla backups: {format_int(restored)}",
        f"Harvested to overwrite: {format_int(harvested)}",
        f"Generated files removed: {format_int(generated_removed)}",
        f"Generated files saved: {format_int(generated_saved)}",
        f"Runtime-replaced overwrite copies: {format_int(len(runtime_replaced))}",
        f"Empty folders removed: {format_int(removed_dirs)}",
        f"Folders left in place: {format_int(remaining_dirs)}",
        f"Folder cleanup skipped: {folder_cleanup_skipped or 'no'}",
        f"Skipped noise items: {format_int(ignored)}",
        f"Protected items skipped: {format_int(whitelisted)}",
        f"Elapsed: {format_duration(elapsed_seconds)}",
    ]
    _conflict_paths(lines, "Identity conflicts", identity_conflicts)
    _conflict_paths(lines, "Overwrite conflicts", overwrite_conflicts)
    _conflict_paths(lines, "Retained backups", retained_backups)
    retained_path = payload.get("retained_backups_path")
    if retained_path:
        lines.extend(["", f"Retained backup folder: {retained_path}"])
    return ResultModel(
        title="Restore Complete",
        subtitle="The game root is back to Clean and new runtime files were handled.",
        rows=rows,
        warnings=tuple(warnings),
        details="\n".join(lines),
    )


def build_toolbar_state(
    state: str,
    profile_name: str,
    game_root: Any,
    deployed_count: int = 0,
    pending_count: int = 0,
    drift_count: int = 0,
    new_count: int = 0,
    blocked_count: int = 0,
    baseline_warning: str = "",
    dirty_reason: str = "",
    profile_warning: str = "",
) -> ToolbarState:
    state = str(state or "Clean")
    profile = str(profile_name or "")
    root = str(game_root or "")
    pending = int(pending_count or 0)
    drift = int(drift_count or 0)
    new = int(new_count or 0)
    blocked = int(blocked_count or 0)
    reason = str(dirty_reason or "").strip()
    profile_warning = str(profile_warning or "").strip()
    review_count = drift + new + blocked
    if state == "Clean":
        if profile_warning:
            return ToolbarState(
                state=state,
                primary_label="Deploy",
                primary_action="deploy",
                primary_tooltip=f"Deploys the active profile '{profile}' to the managed game's root. {profile_warning}",
                status_text=f"Cyberpunk 2077: Blocked · {profile_warning}",
                warning=True,
                launch_enabled=False,
            )
        if baseline_warning:
            return ToolbarState(
                state=state,
                primary_label="Deploy",
                primary_action="deploy",
                primary_tooltip=f"Deploys the active profile '{profile}' to the managed game's root. Baseline is stale. Refresh Clean Baseline is available now.",
                status_text=f"Cyberpunk 2077: Blocked · {baseline_warning}",
                warning=True,
                launch_enabled=False,
            )
        return ToolbarState(
            state=state,
            primary_label="Deploy",
            primary_action="deploy",
            primary_tooltip=f"Deploys the active profile '{profile}' to the managed game's root.",
            status_text="Cyberpunk 2077: Clean",
            warning=False,
            launch_enabled=False,
        )
    if state == "Deployed":
        count = int(deployed_count or 0)
        base = f"Cyberpunk 2077: Deployed ({format_int(count)} files)" if count else "Cyberpunk 2077: Deployed"
        parts = []
        if pending:
            parts.append(f"{format_int(pending)} pending mod changes")
        if drift:
            parts.append(f"{format_int(drift)} drift")
        if new:
            parts.append(f"{format_int(new)} new")
        if blocked:
            parts.append(f"{format_int(blocked)} blocked")
        status_text = base + (" · " + ", ".join(parts) if parts else "")
        if review_count:
            status_text += " · Review"
        if baseline_warning:
            status_text = f"Cyberpunk 2077: Blocked · {baseline_warning}"
        tooltip = f"Return {root} to Clean state for profile '{profile}'. "
        tooltip += f"{format_int(count)} deployed file(s). Owned links are removed and verified backups restored."
        return ToolbarState(
            state=state,
            primary_label="Restore",
            primary_action="restore",
            primary_tooltip=tooltip,
            status_text=status_text,
            warning=bool(blocked or baseline_warning),
            launch_enabled=True,
            redeploy_enabled=True,
            review_count=review_count,
            review_visible=bool(review_count),
        )
    if state == "Dirty":
        parts = [f"{format_int(drift)} drift", f"{format_int(new)} new", f"{format_int(blocked)} blocked"]
        if reason:
            parts.append(reason)
        status_text = f"Cyberpunk 2077: Dirty ({', '.join(parts)})"
        if baseline_warning:
            status_text = f"Cyberpunk 2077: Blocked · {baseline_warning}"
        tooltip = (
            f"Review the pending changes before returning {root} to Clean: {format_int(drift)} drift, {format_int(new)} new, "
            f"{format_int(blocked)} blocked"
            + (f", {reason}" if reason else "")
            + ". Protected files are never unlinked without verified backups."
        )
        return ToolbarState(
            state=state,
            primary_label="Restore",
            primary_action="restore",
            primary_tooltip=tooltip,
            status_text=status_text,
            warning=True,
            launch_enabled=False,
            redeploy_enabled=True,
            review_count=review_count,
            review_visible=bool(review_count),
        )
    if state == "Interrupted":
        return ToolbarState(
            state=state,
            primary_label="Restore",
            primary_action="restore",
            primary_tooltip=f"State Interrupted. Return {root} to Clean before launching or deploying.",
            status_text="Cyberpunk 2077: Interrupted",
            warning=True,
            launch_enabled=False,
        )
    if state in ("Deploying", "Restoring"):
        return ToolbarState(
            state=state,
            primary_label="Working...",
            primary_action="none",
            primary_tooltip=f"Hardlink operation in progress: {state}",
            status_text=f"Cyberpunk 2077: {state}",
            warning=False,
            launch_enabled=False,
        )
    if state == "Error":
        return ToolbarState(
            state=state,
            primary_label="Inspect Report",
            primary_action="inspect",
            primary_tooltip="The hardlink state could not be read. Open the last operation report.",
            status_text="Cyberpunk 2077: State unreadable",
            warning=True,
            launch_enabled=False,
        )
    return ToolbarState(
        state=state,
        primary_label="Deploy",
        primary_action="deploy",
        primary_tooltip=f"Deploys the active profile '{profile}' to the managed game's root.",
        status_text=f"Cyberpunk 2077: {state}",
        warning=False,
        launch_enabled=False,
    )


def build_status_strip(
    state: str,
    profile_name: str,
    game_root: Any,
    deployed_count: int = 0,
    pending_count: int = 0,
    drift_count: int = 0,
    new_count: int = 0,
    blocked_count: int = 0,
    baseline_warning: str = "",
    last_operation: Optional[str] = None,
    dirty_reason: str = "",
    profile_warning: str = "",
) -> StatusStripState:
    toolbar = build_toolbar_state(
        state, profile_name, game_root, deployed_count, pending_count,
        drift_count, new_count, blocked_count, baseline_warning, dirty_reason,
        profile_warning,
    )
    actionable = int(drift_count or 0) + int(new_count or 0) + int(blocked_count or 0)
    review_label = f"Review ({format_int(actionable)})" if actionable else "Review"
    restore_label = None
    if state in ("Deployed", "Dirty"):
        if last_operation == "deploy_clean":
            restore_label = "Undo Deploy"
        elif last_operation in ("deploy", "reconcile"):
            restore_label = "Restore to Clean"
    pill_text = toolbar.status_text
    return StatusStripState(
        pill_text=pill_text,
        pill_tooltip=toolbar.primary_tooltip,
        review_visible=actionable > 0,
        review_label=review_label,
        restore_action_label=restore_label,
        warning=toolbar.warning,
        review_count=actionable,
    )


def clean_error_message(message: Any) -> str:
    text = str(message or "").strip()
    if not text:
        return "The operation failed without an error message."
    if text.startswith(("{", "[")) or ("{" in text and "}" in text and "':" in text):
        return "The operation reported an internal error. Open Last Operation Report for details."
    return text[:700]


def build_report_payload(
    operation: str,
    success: bool,
    elapsed_seconds: Any,
    profile_name: str,
    game_root: Any,
    state_before: str,
    state_after: str,
    result: Any = None,
    error_message: Optional[str] = None,
    timestamp: str = "",
) -> Dict[str, Any]:
    return {
        "schemaVersion": 1,
        "operation": str(operation),
        "success": bool(success),
        "timestamp": timestamp,
        "profile": str(profile_name),
        "gameRoot": str(game_root),
        "stateBefore": str(state_before),
        "stateAfter": str(state_after),
        "elapsedSeconds": round(float(elapsed_seconds or 0.0), 3),
        "error": str(error_message) if error_message else None,
        "result": result if isinstance(result, dict) else None,
    }


def format_report_payload(payload: Dict[str, Any]) -> str:
    payload = _safe_dict(payload)
    operation = str(payload.get("operation") or "operation")
    success = bool(payload.get("success"))
    title = f"Last Operation Report: {operation.title()}"
    lines = [title]
    if payload.get("timestamp"):
        lines.append(f"Recorded: {payload['timestamp']}")
    lines.append(f"Status: {'Complete' if success else 'Failed'}")
    lines.append(f"Profile: {payload.get('profile', '')}")
    lines.append(f"Game root: {payload.get('gameRoot', '')}")
    lines.append(f"State before: {payload.get('stateBefore', '')}")
    lines.append(f"State after: {payload.get('stateAfter', '')}")
    lines.append(f"Elapsed: {format_duration(payload.get('elapsedSeconds', 0))}")
    if not success:
        lines.append(f"Error: {clean_error_message(payload.get('error'))}")
    result = payload.get("result")
    if isinstance(result, dict) and result:
        model = build_result_summary(
            operation,
            result,
            payload.get("elapsedSeconds", 0),
            payload.get("profile", ""),
            payload.get("gameRoot", ""),
            str(payload.get("stateBefore", "")),
            str(payload.get("stateAfter", "")),
        )
        lines.extend(["", *[f"{key}: {value}" for key, value in model.rows]])
        if model.warnings:
            lines.extend(["", "Warnings:"])
            lines.extend(f"  {warning}" for warning in model.warnings)
        lines.extend(["", model.details])
    return "\n".join(lines).strip() + "\n"
