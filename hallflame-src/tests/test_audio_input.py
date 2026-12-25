from types import SimpleNamespace as NS
from hallflame.voice.audio_input import input_options

class FakeSD:
    def __init__(self,fail=False): self.fail=fail;self.checked=[]
    def query_hostapis(self):return [{'name':'MME','default_input_device':1},{'name':'Windows WASAPI','default_input_device':18}]
    def query_devices(self,i):return {'name':'Integrated Microphone','max_input_channels':2}
    def WasapiSettings(self,auto_convert=False):return NS(auto_convert=auto_convert)
    def check_input_settings(self,**kwargs):
        self.checked.append(kwargs)
        if self.fail:raise ValueError('unsupported')

def test_wasapi_default_shared_format_conversion():
    sd=FakeSD();options=input_options(sd,16000)
    assert options['device']==18 and options['extra_settings'].auto_convert
    assert sd.checked[0]['samplerate']==16000 and sd.checked[0]['channels']==1

def test_unsupported_wasapi_keeps_system_default():
    assert input_options(FakeSD(True),16000)=={}

def test_intel_native_stream_uses_hardware_rate_and_returns_16khz_mono():
    import numpy as np
    from hallflame.voice.audio_input import open_input_stream
    class IntelSD(FakeSD):
        def query_devices(self, i):
            return {'name':'Intel Smart Sound','max_input_channels':2,'default_samplerate':48000}
        def InputStream(self, **kw):
            return NS(**kw)
    received=[]
    stream=open_input_stream(IntelSD(),16000,800,lambda raw,frames,*_:received.append((raw,frames)))
    assert (stream.samplerate,stream.channels,stream.dtype,stream.blocksize)==(48000,2,'float32',2400)
    wave=np.repeat(np.tile(np.array([0.25,-0.25],dtype=np.float32),400),3)
    stream.callback(np.column_stack([wave,wave]),2400,None,None)
    raw,frames=received[0]
    result=np.frombuffer(raw,dtype='<i2')
    assert frames==800 and len(result)==800
    assert np.all(result[::2]==8192) and np.all(result[1::2]==-8192)
