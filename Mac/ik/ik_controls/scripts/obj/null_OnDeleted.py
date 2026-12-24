# IK Controls: deleting the Controls node gives every linked parameter its value/animation back.
try:
    if kwargs["node"].userData("ik_controls"):
        import ik_controls
        ik_controls.on_controls_deleted(kwargs["node"])
except Exception as _e:
    print("[IK Controls] OnDeleted:", _e)
