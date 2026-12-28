# IK Signal: deleting the whole signal network gives every driven parameter its value back.
try:
    if kwargs["node"].userData("ik_signal_net"):
        import ik_signal
        ik_signal.on_net_deleted(kwargs["node"])
except Exception as _e:
    print("[IK Signal] OnDeleted:", _e)
