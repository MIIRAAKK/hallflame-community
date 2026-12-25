import {createChatGPT,CHATGPT_USAGE_URL} from "./dist/index.js";
import {createServer} from "node:http";
import {randomBytes,timingSafeEqual} from "node:crypto";
import {spawn,spawnSync} from "node:child_process";
import {once} from "node:events";
import {createInterface} from "node:readline/promises";
import {join,dirname,resolve} from "node:path";
import {fileURLToPath} from "node:url";
import {homedir} from "node:os";
import {existsSync} from "node:fs";
import {stdin,stdout} from "node:process";

const launcher=fileURLToPath(import.meta.url);
const project=dirname(dirname(launcher));
const exe=join(project,".beta","venv","Scripts","python.exe");
const entry=join(project,"bridge","beta.py");
const storageDir=join(process.env.APPDATA||join(homedir(),"AppData","Roaming"),"Hallflame-ChatGPT","account");
function dpapi(mode,data){
  const r=spawnSync(exe,["-I","-S","-B",join(project,"bridge","winprotect.py"),mode],
    {input:Buffer.from(data),windowsHide:true,maxBuffer:8*1024*1024,timeout:15000});
  if(r.status!==0||!r.stdout?.length)throw Error("Windows credential encryption failed.");
  return r.stdout;
}
let checkedAt=0;
const encryption={
  id:"windows-dpapi-current-user-v1",
  isAvailable:()=>{
    if(checkedAt&&Date.now()-checkedAt<60000)return true;
    try{
      const data=randomBytes(32);
      if(!dpapi("decrypt",dpapi("encrypt",data)).equals(data))return false;
      checkedAt=Date.now();return true;
    }catch{return false}
  },
  encrypt:s=>dpapi("encrypt",Buffer.from(s,"utf8")),
  decrypt:b=>dpapi("decrypt",b).toString("utf8")
};
export const chatgpt=createChatGPT({appName:"Hallflame ChatGPT Local",appId:"hallflame-chatgpt-local",redirectPort:0,storageDir,sendHostId:true,credentialEncryption:encryption});
let rl;
function openUrl(url){spawn("rundll32",["url.dll,FileProtocolHandler",url],{windowsHide:true,stdio:"ignore"}).unref()}
function isHallflameRunning(){const r=spawnSync("tasklist.exe",["/FI","IMAGENAME eq hallflame.exe","/NH","/FO","CSV"],{encoding:"utf8",windowsHide:true,timeout:5000});if(r.status!==0)throw Error("Could not check Hallflame process.");return /"hallflame\.exe"/i.test(r.stdout)}
const ask=async text=>(await rl.question(text)).trim();
function same(a,b){const x=Buffer.from(a||""),y=Buffer.from(b);return x.length===y.length&&timingSafeEqual(x,y)}
function json(res,status,data){if(res.writableEnded||res.destroyed)return;res.writeHead(status,{"Content-Type":"application/json","Cache-Control":"no-store"});res.end(JSON.stringify(data))}
export function lookupModel(model,models){
  return model==='gpt-6.3-astra' && models.some(m=>m.slug==='gpt-6-luna') ? 'gpt-6-luna' : undefined;
}
const drawingTools=new Set(['point_at','highlight','clear_drawings','wait_for_user','done','ask_user']);
export async function createBridge(model,auth,account=chatgpt,lookup){
  let active=false;
  const server=createServer(async(req,res)=>{
    if(req.method!=="POST"||req.url!=="/v1/chat/completions"||req.headers.origin||!same(req.headers.authorization,"Bearer "+auth)){json(res,401,{error:{message:"Local Hallflame only."}});return;}
    if(active){json(res,409,{error:{message:"Previous planner step still running."}});return;}
    if(!String(req.headers["content-type"]).startsWith("application/json")){json(res,415,{error:{message:"Expected JSON."}});return;}
    active=true;const abort=new AbortController();res.on("close",()=>{if(!res.writableEnded)abort.abort()});
    try{
      let size=0;const chunks=[];for await(const chunk of req){size+=chunk.length;if(size>24*1024*1024)throw Error("too large");chunks.push(chunk)}
      const body=JSON.parse(Buffer.concat(chunks).toString("utf8"));
      const signal=AbortSignal.any([abort.signal,AbortSignal.timeout(45000)]);
      const readOnly=lookup==='gpt-6-luna' && model==='gpt-6.3-astra' && body.model===lookup
        && Array.isArray(body.tools) && body.tools.every(t=>drawingTools.has(t?.function?.name));
      const selected=readOnly ? lookup : model;
      const result=await account.plannerResponse({model:selected,request:body,signal});
      json(res,200,{id:"hallflame-local",object:"chat.completion",created:Math.floor(Date.now()/1000),model:selected,...result});
      console.log("GPT planner: completed.");
    } catch(err) {
    const code=safeCode(err);
    console.log("ChatGPT planner: "+code+(code==="usage_limit"?" · Manage usage: "+CHATGPT_USAGE_URL:""));
      const status=errorStatus(err);
      json(res,status,{error:{code,message:"ChatGPT planner: "+code}});
    }
    finally{active=false;}
  });
  server.requestTimeout=15000;
  server.headersTimeout=10000;
  server.listen(0,"127.0.0.1");await once(server,"listening");return server;
}
export function safeCode(err) {
  if(err?.name==="TimeoutError")return "timeout";
  if(err?.name==="AbortError")return "cancelled";
  if(err instanceof SyntaxError)return "invalid_request";
  const code=err?.code;
  return typeof code==="string" && /^[a-z_]{2,64}$/.test(code)?code:"planner_error";
}
export function errorStatus(err){
  const code=safeCode(err);
  if (code==="usage_limit" || code.includes("usage_limit_exceeded") || err?.status===429) return 429;
  if (["invalid_token","invalid_grant","reauth_required","not_connected","token_expired","sign_in_required","refresh_token_expired","refresh_token_invalidated"].includes(code)
      || err?.status===401) return 401;
  if (code==="sharing_not_enabled" || err?.status===403) return 403;
  if (code==="timeout" || err?.status===504) return 504;
  if (["invalid_request","invalid_response","response_incomplete"].includes(code) || [400,422].includes(err?.status)) return 422;
  if (["stream_interrupted","planner_busy","network_error","refresh_not_ready"].includes(code) || err?.status===503) return 503;
  if (code==="cancelled") return 499;
  if (err?.status===404) return 404;
  return 502;
}
export function betaEnv(model,port,lookup){
  const env={...process.env};
  for(const key of Object.keys(env)){
    if (/^(OPENAI_|HALLFLAME_|GOOGLE_|GEMINI_|GROQ_API_KEY|ANTHROPIC_API_KEY|NVIDIA_API_KEY|OPENROUTER_API_KEY|PYTHONPATH|PYTHONHOME)/i.test(key))delete env[key];
  }
  return {...env,HALLFLAME_CHATGPT_BETA:"1",HALLFLAME_OPENAI_MODEL:model,
     ...(lookup==='gpt-6-luna' && model==='gpt-6.3-astra'?{HALLFLAME_LOOKUP_MODEL:lookup}:{}),
     HALLFLAME_OPENAI_BASE_URL:"http://127.0.0.1:"+port+"/v1"};
}
export async function listPlanModels(account=chatgpt){
  for(let n=0;;n++){
    try {return await account.listModels({signal:AbortSignal.timeout(14000)})}
    catch(e){
      if(n || !["cancelled","network_error","timeout"].includes(safeCode(e)))throw e;
      await new Promise(resolve=>setTimeout(resolve,650));
    }
  }
}
async function main(){
  if(!existsSync(exe)||!existsSync(entry))throw Object.assign(new Error(),{code:"missing_beta_runtime"});
  if(!encryption.isAvailable())throw Error("Windows account encryption unavailable.");
  console.log("Hallflame — ChatGPT plan (experimental)\nVoice: Gemini Live 1 / Puck. Complex tasks: signed-in ChatGPT plan.\n");
  while(isHallflameRunning()){if((await ask("Quit Hallflame from its flame menu first, then press Enter. Q = quit: ")).toLowerCase()==="q")return;}
  let session=await chatgpt.getSession();
  while(true){
    console.log(session.sharing?"Connected: "+(session.profileLabel||"ChatGPT")+" — ChatGPT plan enabled":"ChatGPT plan not connected.");
    console.log("1. Continue with ChatGPT\n2. Manage usage (ChatGPT settings)\n3. Sign out\nQ. Quit"+(session.sharing?"\nEnter = choose model and start Hallflame":""));
    const choice=(await ask("> ")).toLowerCase();
    if(choice==="q")return;
    if(choice==="2"){openUrl(CHATGPT_USAGE_URL);continue;}
    if(choice==="3"){await chatgpt.disconnect();session=await chatgpt.getSession();continue;}
    if(choice==="1"){console.log("Complete sign-in and approve plan usage in the official browser page. No password or API key is entered here.");session=await chatgpt.signIn({reconsent:session.status==="connected"&&!session.sharing});continue;}
    if(session.sharing && choice==="")break;
  }
  let models;
  try {
    models=(await listPlanModels()).filter(m=>/^gpt/i.test(m.slug)&&!/image|realtime|audio|transcribe|live|search|tts|embed|cyber/i.test(m.slug));
  }catch(e){
    if(!["network_error","cancelled","timeout"].includes(safeCode(e)))throw e;
    console.log("The model list is temporarily unavailable. The signed-in planner will retry GPT-6.3 Astra when needed.");
    models=[{displayName:"GPT-6.3 Astra",slug:"gpt-6.3-astra"}];
  }
  if(!models.length)throw Error("No eligible GPT models in this account.");
  console.log("\nAvailable models:");models.forEach((m,i)=>console.log((i+1)+". "+m.displayName+" ("+m.slug+")"));
  const recommended=models.findIndex(m=>m.slug==="gpt-6.3-astra");const def=recommended>=0?recommended:0;
  const selected=await ask("Choose number (Enter = "+models[def].displayName+"): ");
  const idx=selected===""?def:Number(selected)-1;if(!Number.isInteger(idx)||!models[idx])throw Error("Invalid model choice.");
  const model=models[idx].slug;
  console.log("\nThis mode sends task text, visible window screenshots and interface elements to OpenAI when GPT handles complex tasks. Your ChatGPT plan allowance is used. Gemini Live still handles voice and instant commands. Close sensitive windows. Check usage at "+CHATGPT_USAGE_URL);
  console.log("Gemini Live receives the microphone when unmuted and the active window when screen feed is on.");
  if((await ask("Start with "+models[idx].displayName+"? Enter = start, Q = cancel: "))!=="")return;
  if(isHallflameRunning())throw Error("Another Hallflame is running; quit it first.");
  const lookup=lookupModel(model,models);
  const auth=randomBytes(32).toString("hex"); const server=await createBridge(model,auth,chatgpt,lookup);
  const port=server.address().port;
  let child,stopping=false;
  const stop=()=>{
    stopping=true;
    child?.stdin?.end();
    server.close();
  };
  process.once("SIGINT",stop);
  process.once("SIGTERM",stop);
  rl.close();
  console.log("Hallflame ChatGPT (Beta) started. Keep this window open. Quit from the flame menu.");
  try{
    while(!stopping){
      child=spawn(exe,["-I","-B","-X","utf8",entry],{
        cwd:join(project,"hallflame-src"),env:betaEnv(model,port,lookup),stdio:["pipe","ignore","ignore"],windowsHide:true});
      child.stdin.on("error",()=>{});
      child.stdin.write(auth+"\n");
      const [code]=await once(child,"exit");
      if(code!==75){
        if(code===73)console.log("Another Beta session is already running.");
        else if(code!==0&&!stopping)console.log("Beta stopped. Check the separate Beta log.");
        break;
      }
    }
  }finally{
    server.close();
    server.closeAllConnections();
    process.removeListener("SIGINT",stop);
    process.removeListener("SIGTERM",stop);
  }
}
if (process.argv[1] && resolve(process.argv[1])===launcher) {
  if(process.argv.includes("--self-test")){
    const ok=encryption.isAvailable()&&existsSync(exe)&&existsSync(entry);
    console.log("Beta runtime and DPAPI: "+(ok?"PASS":"FAIL"));
    if(!ok)process.exitCode=1;
  } else {
    rl=createInterface({input:stdin,output:stdout});
    main().catch(err=>{
      console.error("Hallflame ChatGPT could not start: "+safeCode(err));
      process.exitCode=1;
    }).finally(()=>rl.close());
  }
}
