# IK Signal: deleting a signal node gives the driven parameter its original keys or value back.
try:
    if kwargs["node"].userData("ik_signal"):
        import ik_signal
        ik_signal.on_signal_deleted(kwargs["node"])
except Exception as _e:
    print("[IK Signal] OnDeleted:", _e)
