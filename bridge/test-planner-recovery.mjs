import assert from "node:assert/strict";
import {plannerResponse} from "./dist/planner.js";
const model="gpt-6-luna";
const tool=(name,properties={},required=[])=>({type:"function",function:{name,description:name,parameters:{type:"object",properties,required}}});
const request={model,messages:[{role:"system",content:"Only guide the user."},{role:"user",content:"Explain a safe Blender operation; use the approved tool."}],tools:[tool("point_at",{x:{type:"integer"},y:{type:"integer"}},["x","y"]),tool("done"),tool("ask_user")]};
const response=(name,args)=>({status:"completed",output:[{type:"function_call",namespace:"hallflame",call_id:"test_1",name,arguments:JSON.stringify(args)}]});
const sse=r=>new Response("data: "+JSON.stringify({type:"response.completed",response:r})+"\n\n",{headers:{"content-type":"text/event-stream"}});
const abort=new AbortController();
let calls=[];
globalThis.fetch=async(_,o)=>{calls.push(JSON.parse(o.body));return sse(calls.length===1?response("point_at",{x:1001,y:50}):response("point_at",{x:500,y:50}));};
const result=await plannerResponse("test-only",{model,request},abort.signal);
assert.equal(calls.length,2);assert.equal(result.choices[0].message.tool_calls[0].function.name,"point_at");
assert.match(calls[1].instructions,/valid.*tool/i);assert.deepEqual(calls[0].input,calls[1].input);
for (const status of [422,429,401]){
  let count=0;globalThis.fetch=async()=>{count++;return new Response('{}',{status});};
  await assert.rejects(plannerResponse("test-only",{model,request},abort.signal));assert.equal(count,1);
}
calls=[];globalThis.fetch=async(_,o)=>{calls.push(JSON.parse(o.body));return sse(response("point_at",{x:10001,y:50}));};
await assert.rejects(plannerResponse("test-only",{model,request},abort.signal),e=>e.code==="invalid_response");assert.equal(calls.length,2);
console.log('PASS: bounded invalid-response recovery; no retry on HTTP 422/429/401; fail closed');