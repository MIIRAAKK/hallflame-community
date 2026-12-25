// GUI control plane: only fixed commands; secrets and planner remain in the existing trusted Node bridge.
import {chatgpt, createBridge, betaEnv, listPlanModels, safeCode, lookupModel} from './launcher.mjs';
import {createInterface} from 'node:readline';
import {randomBytes} from 'node:crypto';
import {spawn,spawnSync} from 'node:child_process';
import {once} from 'node:events';
import {dirname,join,resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
const file=fileURLToPath(import.meta.url), root=dirname(dirname(file));
const runtime=join(root,'.beta','venv','Scripts','python.exe'), entry=join(root,'bridge','beta.py');
const eligible=m=>typeof m.slug==='string' && /^gpt/i.test(m.slug) && !/image|realtime|audio|transcribe|live|search|tts|embed|cyber/i.test(m.slug);
const cleanModels=ms=>ms.filter(eligible).slice(0,100).map(m=>({slug:m.slug,label:String(m.displayName||m.slug).slice(0,80)}));
export class GuiController {
  constructor(deps={}) {
    this.account=deps.account||chatgpt;this.fetchModels=deps.fetchModels||(()=>listPlanModels(this.account));
    this.openBridge=deps.openBridge||createBridge;this.spawnBeta=deps.spawnBeta||spawn;
    this.otherRunning=deps.otherRunning||(()=> {const r=spawnSync('tasklist.exe',['/FI','IMAGENAME eq hallflame.exe','/NH','/FO','CSV'],{encoding:'utf8',windowsHide:true,timeout:5000});return r.status!==0||/"hallflame\.exe"/i.test(r.stdout);});
    this.emit=deps.emit||(()=>{}); this.models=[];this.running=false;this.busy=false;this.closing=false;this.stopRequested=false;
  }
  publishSession(s){this.session=s;this.emit({event:'session',status:s.status,sharing:!!s.sharing,profile:s.sharing?'ChatGPT':null});}
  async refresh(){const s=await this.account.getSession();this.publishSession(s);this.models=[];
    if(s.sharing){try{this.models=cleanModels(await this.fetchModels());}catch(e){if(!['network_error','cancelled','timeout'].includes(safeCode(e)))throw e;this.models=[{slug:'gpt-6.3-astra',label:'GPT-6.3 Astra'}];this.emit({event:'notice',code:'model_list_temporarily_unavailable'});}}
    this.emit({event:'models',models:this.models});
  }
  async dispatch(msg){
    const cmd=msg?.command;
    if(cmd==='quit'){this.closing=true;this.account.cancelSignIn();this.stop();return;}
    if(cmd==='stop'){this.stop();return;}
    if(cmd==='cancel_signin'){this.account.cancelSignIn();return;}
    if(['text','mute','stop_task'].includes(cmd)){
      if(!this.running||!this.child?.stdin?.writable){this.emit({event:'error',code:'beta_not_running'});return;}
      if(cmd==='text' && (typeof msg.text!=='string'||!msg.text.trim()||msg.text.length>2000)){this.emit({event:'error',code:'invalid_text'});return;}
      if(cmd==='mute' && typeof msg.muted!=='boolean'){this.emit({event:'error',code:'invalid_command'});return;}
      const message=cmd==='text'?{command:'text',text:msg.text}:cmd==='mute'?{command:'mute',muted:msg.muted}:{command:'stop_task'};
      this.child.stdin.write(JSON.stringify(message)+'\n');return;
    }
    if(this.busy||this.running||this.closing){this.emit({event:'error',code:'busy'});return;}
    if(!['refresh','signin','signout','start'].includes(cmd)){this.emit({event:'error',code:'invalid_command'});return;}
    this.busy=true;this.emit({event:'busy',busy:true});
    try{
      if(cmd==='refresh')await this.refresh();
      else if(cmd==='signin'){const s=await this.account.getSession();await this.account.signIn({reconsent:s.status==='connected'&&!s.sharing});await this.refresh();}
      else if(cmd==='signout'){await this.account.disconnect();await this.refresh();}
      else {
        const s=await this.account.getSession();if(!s.sharing)throw Object.assign(new Error(),{code:'sign_in_required'});
        if(!this.models.some(m=>m.slug===msg.model))throw Object.assign(new Error(),{code:'invalid_model'});
        if(this.otherRunning())throw Object.assign(new Error(),{code:'original_running'});
        this.running=true;this.stopRequested=false;this.emit({event:'running',running:true,phase:'starting'});
        this.runPromise=this.supervise(msg.model);
      }
    }catch(e){this.emit({event:'error',code:safeCode(e)});}
    finally{this.busy=false;this.emit({event:'busy',busy:false});}
  }
  stop(){this.stopRequested=true;if(this.running){this.emit({event:'running',running:true,phase:'stopping'});this.child?.stdin?.end();}}
  async supervise(model){let server;
    try{
      const lookup=lookupModel(model,this.models);
      const auth=randomBytes(32).toString('hex');server=await this.openBridge(model,auth,this.account,lookup);const port=server.address().port;
      while(!this.stopRequested&&!this.closing){
        const child=this.child=this.spawnBeta(runtime,['-I','-B','-X','utf8',entry],{cwd:join(root,'hallflame-src'),env:betaEnv(model,port,lookup),stdio:['pipe','ignore','ignore'],windowsHide:true});
        child.stdin.on('error',()=>{});child.stdin.write(auth+'\n');this.emit({event:'running',running:true,phase:'running'});
        const [code]=await once(child,'exit');this.child=null;
        if(code===75&&!this.stopRequested&&!this.closing)continue;
        if(code===73)this.emit({event:'error',code:'already_running'});
        else if(code!==0&&!this.stopRequested&&!this.closing)this.emit({event:'error',code:'beta_stopped'});
        break;
      }
    }catch(e){this.emit({event:'error',code:safeCode(e)});}
    finally{if(server){server.close();server.closeAllConnections();}this.child=null;this.running=false;this.emit({event:'running',running:false,phase:'stopped'});}
  }
}
if(process.argv[1]&&resolve(process.argv[1])===file){
  const emit=e=>process.stdout.write('HF_GUI:'+JSON.stringify(e)+'\n');
  const ctl=new GuiController({emit}); const input=createInterface({input:process.stdin,crlfDelay:Infinity});
  input.on('line',line=>{if(line.length>4096)return;let m;try{m=JSON.parse(line)}catch{return;}void ctl.dispatch(m);if(m.command==='quit')input.close();});
  input.on('close',()=>{ctl.closing=true;ctl.account.cancelSignIn();ctl.stop();});
  // When the command pipe closes, the Beta's existing parent-pipe watcher shuts the assistant down gracefully.
  process.once('SIGINT',()=>input.close());process.once('SIGTERM',()=>input.close());
}
