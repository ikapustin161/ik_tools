# IK Controls: re-attach event callbacks (ramp sync, rename repair) when a Controls node is pasted or duplicated.
try:
    if kwargs["node"].userData("ik_controls"):
        import ik_controls
        ik_controls.on_controls_loaded(kwargs["node"])
except Exception as _e:
    print("[IK Controls] OnCreated:", _e)
