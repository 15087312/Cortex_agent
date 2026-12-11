"""macOS 系统隐私权限统一检查与申请封装

诚实原则：
- 不绕过 macOS TCC；系统授权弹窗仍由 macOS 控制。
- PyObjC/系统框架不可用时返回 state="unknown" 与手动设置路径，绝不假装已授权。
- 屏幕录制、辅助功能在授权后通常需要重启应用，明确返回 restart_required=True。
"""
from __future__ import annotations

import subprocess
import sys
import threading
from typing import Any, Dict, List

from utils.logger import setup_logger

logger = setup_logger("system_permissions")

SETTINGS_URLS: Dict[str, str] = {
    "microphone": "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone",
    "screen_recording": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
    "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
    "notifications": "x-apple.systempreferences:com.apple.preference.notifications",
}

SUPPORTED_PERMISSIONS = ("microphone", "screen_recording", "accessibility", "notifications")


def _make_perm(
    state: str,
    *,
    can_request: bool,
    restart_required: bool = False,
    permission: str = "",
    message: str = "",
) -> Dict[str, Any]:
    return {
        "state": state,
        "can_request": can_request,
        "restart_required": restart_required,
        "settings_url": SETTINGS_URLS.get(permission, ""),
        "message": message,
    }


def microphone_status() -> Dict[str, Any]:
    if sys.platform != "darwin":
        return _make_perm("granted", can_request=False, permission="microphone", message="非 macOS 平台无需 TCC 授权")
    try:
        import AVFoundation  # type: ignore

        media_type = getattr(AVFoundation, "AVMediaTypeAudio", "soun")
        status = int(AVFoundation.AVCaptureDevice.authorizationStatusForMediaType_(media_type))
        # AVAuthorizationStatus: 0=NotDetermined, 1=Restricted, 2=Denied, 3=Authorized
        if status == 3:
            return _make_perm("granted", can_request=False, permission="microphone", message="麦克风权限已授予")
        if status == 0:
            return _make_perm("not_determined", can_request=True, permission="microphone", message="尚未申请麦克风权限")
        if status == 1:
            return _make_perm("restricted", can_request=False, permission="microphone", message="麦克风权限受系统策略限制")
        return _make_perm(
            "denied",
            can_request=False,
            permission="microphone",
            message="麦克风权限已被拒绝，请在 系统设置 → 隐私与安全性 → 麦克风 中开启",
        )
    except Exception as e:
        logger.debug(f"[permissions] 麦克风权限检测不可用: {e}")
        return _make_perm(
            "unknown",
            can_request=True,
            permission="microphone",
            message="无法自动检测麦克风权限，请在 系统设置 → 隐私与安全性 → 麦克风 中确认",
        )


def request_microphone() -> Dict[str, Any]:
    cur = microphone_status()
    if cur["state"] in ("granted", "denied", "restricted"):
        return cur
    if sys.platform != "darwin":
        return cur
    try:
        import AVFoundation  # type: ignore

        media_type = getattr(AVFoundation, "AVMediaTypeAudio", "soun")
        done = threading.Event()
        granted_box = {"ok": False}

        def _cb(granted: bool) -> None:
            granted_box["ok"] = bool(granted)
            done.set()

        AVFoundation.AVCaptureDevice.requestAccessForMediaType_completionHandler_(media_type, _cb)
        done.wait(timeout=15.0)
        if done.is_set():
            if granted_box["ok"]:
                return _make_perm("granted", can_request=False, permission="microphone", message="麦克风权限已授予")
            return _make_perm(
                "denied",
                can_request=False,
                permission="microphone",
                message="麦克风权限被拒绝，请在 系统设置 → 隐私与安全性 → 麦克风 中开启",
            )
        return microphone_status()
    except Exception as e:
        logger.debug(f"[permissions] 申请麦克风权限失败: {e}")
        return _make_perm(
            "unknown",
            can_request=True,
            permission="microphone",
            message="请在 系统设置 → 隐私与安全性 → 麦克风 中手动授权",
        )


def screen_recording_status() -> Dict[str, Any]:
    if sys.platform != "darwin":
        return _make_perm("granted", can_request=False, permission="screen_recording", message="非 macOS 平台无需 TCC 授权")
    try:
        from Quartz import CGPreflightScreenCaptureAccess  # type: ignore

        ok = bool(CGPreflightScreenCaptureAccess())
        if ok:
            return _make_perm("granted", can_request=False, restart_required=False, permission="screen_recording", message="屏幕录制权限已授予")
        return _make_perm(
            "denied",
            can_request=True,
            restart_required=True,
            permission="screen_recording",
            message="未授予屏幕录制权限；授权后通常需要重启应用生效",
        )
    except Exception as e:
        logger.debug(f"[permissions] Quartz 屏幕录制检测不可用: {e}")
        return _make_perm(
            "unknown",
            can_request=True,
            restart_required=True,
            permission="screen_recording",
            message="请在 系统设置 → 隐私与安全性 → 屏幕录制 中手动授权，授权后需重启应用",
        )


def request_screen_recording() -> Dict[str, Any]:
    cur = screen_recording_status()
    if cur["state"] == "granted" or sys.platform != "darwin":
        return cur
    try:
        from Quartz import CGRequestScreenCaptureAccess  # type: ignore

        ok = bool(CGRequestScreenCaptureAccess())
        try:
            from utils.screen_capture import init_screen_permission
            init_screen_permission()
        except Exception:
            pass
        if ok:
            return _make_perm("granted", can_request=False, restart_required=False, permission="screen_recording", message="屏幕录制权限已授予")
        return _make_perm(
            "denied",
            can_request=True,
            restart_required=True,
            permission="screen_recording",
            message="已发起屏幕录制权限申请；请在系统设置中勾选并重启应用后生效",
        )
    except Exception as e:
        logger.debug(f"[permissions] 申请屏幕录制权限失败: {e}")
        return _make_perm(
            "unknown",
            can_request=True,
            restart_required=True,
            permission="screen_recording",
            message="请在 系统设置 → 隐私与安全性 → 屏幕录制 中手动授权并重启应用",
        )


def accessibility_status() -> Dict[str, Any]:
    if sys.platform != "darwin":
        return _make_perm("granted", can_request=False, permission="accessibility", message="非 macOS 平台无需 TCC 授权")
    try:
        from ApplicationServices import AXIsProcessTrusted  # type: ignore

        ok = bool(AXIsProcessTrusted())
        if ok:
            return _make_perm("granted", can_request=False, restart_required=False, permission="accessibility", message="辅助功能权限已授予")
        return _make_perm(
            "not_determined",
            can_request=True,
            restart_required=True,
            permission="accessibility",
            message="未授予辅助功能权限；授权后可能需要重启应用生效",
        )
    except Exception as e:
        logger.debug(f"[permissions] 辅助功能权限检测不可用: {e}")
        return _make_perm(
            "unknown",
            can_request=True,
            restart_required=True,
            permission="accessibility",
            message="请在 系统设置 → 隐私与安全性 → 辅助功能 中手动授权",
        )


def request_accessibility() -> Dict[str, Any]:
    cur = accessibility_status()
    if cur["state"] == "granted" or sys.platform != "darwin":
        return cur
    try:
        from ApplicationServices import AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt  # type: ignore

        ok = bool(AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: True}))
        if ok:
            return _make_perm("granted", can_request=False, restart_required=False, permission="accessibility", message="辅助功能权限已授予")
        return _make_perm(
            "denied",
            can_request=True,
            restart_required=True,
            permission="accessibility",
            message="已触发系统辅助功能授权提示；请在系统设置中开启并重启应用",
        )
    except Exception as e:
        logger.debug(f"[permissions] 申请辅助功能权限失败: {e}")
        return _make_perm(
            "unknown",
            can_request=True,
            restart_required=True,
            permission="accessibility",
            message="请在 系统设置 → 隐私与安全性 → 辅助功能 中手动授权",
        )


def notification_status() -> Dict[str, Any]:
    if sys.platform != "darwin":
        return _make_perm("granted", can_request=False, permission="notifications", message="非 macOS 平台无需系统通知授权")
    return _make_perm(
        "unknown",
        can_request=True,
        restart_required=False,
        permission="notifications",
        message="可在 系统设置 → 通知 中管理通知权限",
    )


def request_notification() -> Dict[str, Any]:
    return notification_status()


def get_all_permissions_status() -> Dict[str, Dict[str, Any]]:
    return {
        "microphone": microphone_status(),
        "screen_recording": screen_recording_status(),
        "accessibility": accessibility_status(),
        "notifications": notification_status(),
    }


def request_permissions(names: List[str]) -> Dict[str, Dict[str, Any]]:
    handlers = {
        "microphone": request_microphone,
        "screen_recording": request_screen_recording,
        "accessibility": request_accessibility,
        "notifications": request_notification,
    }
    results: Dict[str, Dict[str, Any]] = {}
    for name in names:
        key = str(name or "").strip().lower()
        fn = handlers.get(key)
        if fn is not None:
            results[key] = fn()
    return results


def open_system_settings(permission: str) -> bool:
    """在 macOS 上打开对应的隐私系统设置面板。"""
    if sys.platform != "darwin":
        return False
    url = SETTINGS_URLS.get(str(permission or "").strip().lower(), "")
    if not url:
        return False
    try:
        subprocess.Popen(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception as e:
        logger.debug(f"[permissions] 打开系统设置失败 ({permission}): {e}")
        return False
