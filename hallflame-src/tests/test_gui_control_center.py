import importlib.util
import json
from pathlib import Path
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication
from hallflame.gui_control import dispatch


def test_private_pipe_restricted():
    seen=[]
    args=dict(on_text=lambda text:seen.append(('text',text)),on_mute=lambda m:seen.append(('mute',m)),on_stop=lambda:seen.append(('stop',)))
    for value in ({'command':'text','text':'open Blender'}, {'command':'mute','muted':True},{'command':'stop_task'}):
        assert dispatch(json.dumps(value),**args)
    assert seen==[('text','open Blender'),('mute',True),('stop',)]
    for value in ({'command':'exec','text':'bad'},{'command':'mute','muted':1},{'command':'text','text':'x'*2001},{'command':'text','text':'a','other':1}):
        assert not dispatch(json.dumps(value),**args)
    assert not dispatch('not json',**args)


def test_control_center_workflow():
    path=Path(__file__).resolve().parents[2]/'bridge'/'control-center.py'
    spec=importlib.util.spec_from_file_location('hallflame_control_center',path)
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    app=QApplication.instance() or QApplication([])
    class Mock(QObject):
        event=Signal(object)
        def __init__(self):super().__init__();self.calls=[]
        def send(self,name,**data):self.calls.append((name,data))
        def close(self):pass
    mock=Mock();w=mod.ControlCenter(mock,external_check=lambda:False)
    assert mock.calls[-1]==('refresh',{}) and not w.start.isEnabled()
    mock.event.emit({'event':'session','status':'connected','sharing':True})
    mock.event.emit({'event':'models','models':[{'slug':'gpt-6-luna','label':'Luna'}]})
    assert w.start.isEnabled();w.start.click();assert mock.calls[-1]==('start',{'model':'gpt-6-luna'})
    mock.event.emit({'event':'running','running':True,'phase':'running'})
    assert w.send.isEnabled() and not w.start.isEnabled() and not w.key.isEnabled()
    w.text.setText('open Blender');w.send.click();assert mock.calls[-1]==('text',{'text':'open Blender'})
    w.mic_off.click();assert mock.calls[-1]==('mute',{'muted':True})
    w.stop_task.click();assert mock.calls[-1]==('stop_task',{})
    w.stop.click();assert mock.calls[-1]==('stop',{})
    mock.event.emit({'event':'running','running':False,'phase':'stopped'});assert w.start.isEnabled()
    w.close()