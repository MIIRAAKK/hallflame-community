from hallflame.executor.actions import guide_changed
from hallflame.agent.tools import GUIDE_PROMPT, GUIDE_PLANNER_PROMPT

def test_canvas_change_detected_without_uia_change():
    a=("same", bytes([40]*1296))
    b=("same", bytes([90]*60+[40]*1236))
    c=("same", bytes([90]*2+[40]*1294))
    assert guide_changed(a,b)
    assert not guide_changed(a,c)
    assert guide_changed(a,("different",a[1]))

def test_tiny_blender_dropdown_detected():
    a=bytes([40]*(96*54))
    b=bytearray(a)
    for y in range(5, 14):
        for x in range(8, 14):
            b[y*96+x]=95
    assert guide_changed(("same",a),("same",bytes(b)))
    c=bytearray(a)
    c[100]=90
    assert not guide_changed(("same",a),("same",bytes(c)))

def test_guide_prompts_require_russian_and_local_wait():
    assert "Russian" in GUIDE_PROMPT
    assert "RUSSIAN" in GUIDE_PLANNER_PROMPT
    assert "automatically waits" in GUIDE_PROMPT
