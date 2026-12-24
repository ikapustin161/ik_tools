# IK Signal: when a scene with signals loads, watch their target parameters again
# (a signal whose parameter loses its link is removed).
try:
    if kwargs["node"].userData("ik_signal"):
        import ik_signal
        ik_signal.on_signal_loaded(kwargs["node"])
except Exception as _e:
    print("[IK Signal] OnLoaded:", _e)
