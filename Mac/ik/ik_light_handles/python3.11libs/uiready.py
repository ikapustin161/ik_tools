# IK Light Handles: start the auto-enter hook once the UI is ready.
# Houdini runs every uiready.py on HOUDINI_PATH, and only in interactive
# sessions (unlike scripts/456.py, where only the first one found runs).
try:
    import ik_light_handles_autostart
    ik_light_handles_autostart.install()
except Exception as exc:
    print("IK Light Handles: startup failed:", exc)
