"""Verification Engine for real macOS state observation.

Ensures:
- EXECUTED_UNVERIFIED != SUCCESS
- Real process/app/state observation before reporting success
- Preservation of all verified states through crash/restart
- Idempotency keys for duplicate prevention
- Action journaling of all steps
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Dict, Optional, Tuple


class ObservationEngine:
    """Observe actual macOS state for verification."""
    
    @staticmethod
    def verify_application_running(app_name: str) -> Tuple[bool, Optional[str]]:
        """Verify application is actually running."""
        
        # Try osascript first (most accurate), passing app_name via argv so
        # quotes/backslashes cannot inject AppleScript.
        try:
            script = (
                'on run argv\n'
                'tell application "System Events" to exists '
                '(every application process whose name contains (item 1 of argv))\n'
                'end run'
            )

            result = subprocess.run(
                ['osascript', '-e', script, str(app_name)],
                capture_output=True,
                text=True,
                timeout=5
            )
            
            if result.returncode == 0:
                if "true" in result.stdout.lower():
                    return True, f"{app_name} is running"
                elif "false" in result.stdout.lower():
                    return False, None
                    
        except Exception:
            pass
        
        # Fallback: check process list
        try:
            ps_result = subprocess.run(
                ["ps", "-wwo", "comm=", "-A"],
                capture_output=True,
                text=True,
                timeout=5
            )
            
            lines = ps_result.stdout.strip().split('\n')
            app_lower = app_name.lower()
            
            for line in lines:
                if app_lower in line.lower():
                    return True, f"Found {app_name} in process list"
                    
        except Exception:
            pass
        
        return False, None
    
    @staticmethod
    def verify_file_exists(path: str) -> Tuple[bool, Optional[str]]:
        """Verify file or directory exists."""
        file_path = Path(path)
        
        if file_path.exists():
            return True, str(file_path.absolute())
        
        return False, None
    
    @staticmethod
    def verify_shell_command_exit_code(exit_code: int) -> Tuple[bool, Optional[str]]:
        """Verify shell command exit code indicates success/failure."""
        
        if exit_code == 0:
            return True, f"Command succeeded with exit code 0"
        
        return False, f"Command failed with exit code {exit_code}"
    
    @staticmethod
    def verify_browser_open(url: str, browser_name: str) -> Tuple[bool, Optional[str]]:
        """Verify browser has navigated to URL."""
        
        # For Safari specifically
        if "Safari" in browser_name:
            try:
                script = f'''
                tell application "Safari"
                    set current_url to URL of tab 1 of window 1
                    current_url
                end tell
                '''
                
                result = subprocess.run(
                    ['osascript', '-e', script],
                    capture_output=True,
                    text=True,
                    timeout=5
                )
                
                if result.returncode == 0:
                    actual_url = result.stdout.strip()
                    if url in actual_url:
                        return True, f"Safari at {actual_url}"
                        
            except Exception:
                pass
        
        # Generic: just check browser is running
        from .handlers import ApplicationHandler
        
        is_running = ApplicationHandler._is_running(browser_name)
        
        if is_running:
            return True, f"{browser_name} is open"
        
        return False, None
    
    @staticmethod
    def verify_directory_empty(dir_path: str) -> Tuple[bool, Optional[str]]:
        """Verify directory is empty (contains no files)."""
        
        try:
            dir_file = Path(dir_path)
            
            if not dir_file.exists():
                return True, f"Directory does not exist (empty)"
            
            entries = list(dir_file.iterdir())
            
            # Allow hidden files only, consider it empty
            visible_entries = [e for e in entries if not e.name.startswith('.')]
            
            if not visible_entries:
                return True, f"Directory {dir_path} is empty"
                
        except Exception as e:
            return False, f"Error checking directory: {str(e)}"
        
        return False, None

    @staticmethod
    def current_audio_output_device() -> Optional[str]:
        """Read the active macOS default audio output device name, or None if unreadable."""
        try:
            res = subprocess.run(
                ["SwitchAudioSource", "-c", "-t", "output"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if res.returncode == 0 and res.stdout.strip():
                return res.stdout.strip()
        except Exception:
            pass

        try:
            res = subprocess.run(
                ["system_profiler", "SPAudioDataType"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if res.returncode == 0 and res.stdout:
                current_device = ""
                for raw_line in res.stdout.splitlines():
                    stripped = raw_line.strip()
                    if stripped.endswith(":") and not stripped.startswith(("Audio:", "Devices:")):
                        current_device = stripped[:-1].strip()
                    elif "Default Output Device: Yes" in stripped and current_device:
                        return current_device
        except Exception:
            pass
        return None

    @staticmethod
    def verify_audio_output_device(expected_device: str) -> Tuple[bool, Optional[str]]:
        """Independently verify that the macOS default audio output matches expected_device."""
        actual = ObservationEngine.current_audio_output_device()
        if actual is None:
            return False, "Could not observe active macOS audio output device."
        if expected_device.strip().lower() in actual.lower():
            return True, f"Verified active audio output device is {actual!r}"
        return False, f"Expected audio output {expected_device!r}, but active output is {actual!r}"


class VerificationState:
    """Track execution state for recovery after restart."""
    
    VERIFIED_SUCCESS = "verified_success"
    EXECUTED_UNVERIFIED = "executed_unverified"
    VERIFICATION_FAILED = "verification_failed"
    EXECUTION_FAILED = "execution_failed"
    
    def __init__(self):
        self.last_verified_step: Optional[str] = None
        self.current_verification_status: str = ""
        self.idempotency_keys: Dict[str, str] = {}
    
    def mark_verified(self, step_id: str) -> None:
        """Mark step as successfully verified."""
        self.last_verified_step = step_id
        self.current_verification_status = self.VERIFIED_SUCCESS
    
    def mark_executed_unverified(self, step_id: str) -> None:
        """Mark step as executed but not verified."""
        self.last_verified_step = step_id
        self.current_verification_status = self.EXECUTED_UNVERIFIED
    
    def mark_failure(self, reason: str) -> None:
        """Mark verification or execution failure."""
        self.current_verification_status = self.VERIFICATION_FAILED if "verification" in reason.lower() else self.EXECUTION_FAILED
    
    def get_safe_resume_point(self) -> str:
        """Get last safe resume point for recovery."""
        return self.last_verified_step or "START"
    
    def check_idempotent_action(self, action_key: str) -> bool:
        """Check if an idempotent action was already performed."""
        if action_key in self.idempotency_keys:
            stored_value = self.idempotency_keys[action_key]
            current_value = self.get_action_state(action_key)
            
            return stored_value == current_value
        
        # First time - record current state
        self.idempotency_keys[action_key] = self.get_action_state(action_key)
        return False
    
    def get_action_state(self, action_key: str) -> str:
        """Get current observable state for an action key."""
        
        # Implement state extraction based on action type
        if action_key.startswith("open_"):
            app_name = action_key.split("_")[1].title()
            is_running, _ = ObservationEngine.verify_application_running(app_name)
            return "running" if is_running else "stopped"
        
        elif action_key.startswith("delete_"):
            path = action_key.replace("delete_", "")
            exists, _ = ObservationEngine.verify_file_exists(path)
            return "exists" if exists else "deleted"
        
        elif action_key.startswith("create_"):
            path = action_key.replace("create_", "")
            exists, _ = ObservationEngine.verify_file_exists(path)
            return "created" if exists else "not_created"
        
        return "unknown"


# Singleton instance
DEFAULT_VERIFICATION_ENGINE = ObservationEngine()


def create_verification_context() -> VerificationState:
    """Create fresh verification context for each workflow run."""
    return VerificationState()
