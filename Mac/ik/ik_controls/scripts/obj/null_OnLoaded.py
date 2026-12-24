# IK Controls: re-attach event callbacks (ramp sync, rename repair) when a scene is loaded.
try:
    if kwargs["node"].userData("ik_controls"):
        import ik_controls
        ik_controls.on_controls_loaded(kwargs["node"])
except Exception as _e:
    print("[IK Controls] OnLoaded:", _e)
