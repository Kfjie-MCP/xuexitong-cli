import test from "node:test";
import assert from "node:assert/strict";
import { once } from "node:events";
import { createServer } from "node:http";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createGateway } from "../src/app.mjs";
import { SCOPE, WRITE_SCOPE } from "../src/provider.mjs";

test("作业权限隔离，旧令牌不得写入或通过刷新扩大授权", async t => {
  const dir = mkdtempSync(join(tmpdir(), "xxt-write-"));
  let calls = 0;
  const upstream = createServer((req,res) => {
    calls++;
    res.setHeader("Content-Type","application/json");
    res.end(JSON.stringify({result:{tools:["read_pending_homework","save_homework_draft","submit_homework"].map(name=>({name}))}}));
  }).listen(0,"127.0.0.1");
  await once(upstream, "listening");
  const {app,provider}=createGateway({publicUrl:"https://example.test",
    upstreamUrl:"http://127.0.0.1:"+upstream.address().port, database:join(dir,"test.db"),password:"test"});
  const server=app.listen(0,"127.0.0.1");
  t.after(()=>{server.close();upstream.close();provider.close();rmSync(dir,{recursive:true,force:true});});
  await once(server,"listening");
  const call=(token,body)=>fetch("http://127.0.0.1:"+server.address().port+"/xuexitong/mcp",{
    method:"POST",headers:{"content-type":"application/json",authorization:"Bearer "+token.access_token},
    body:JSON.stringify(body)});
  assert.deepEqual(provider.checkScopes([]),[SCOPE]);
  assert.throws(()=>provider.checkScopes(["wildcard"]));
  const read=provider.issueTokens({clientId:"a",scopes:[SCOPE]});
  const write=provider.issueTokens({clientId:"a",scopes:[SCOPE,WRITE_SCOPE]});
  await assert.rejects(provider.exchangeRefreshToken({client_id:"a"},read.refresh_token,[SCOPE,WRITE_SCOPE]));
  for(const name of ["save_homework_draft","submit_homework"]){
    const body={method:"tools/call",params:{name,arguments:{}}};
    assert.equal((await call(read,body)).status,403);
    assert.equal((await call(read,[body])).status,400);
    assert.equal((await call(write,body)).status,200);
  }
  assert.equal(calls,2);
  const {result}=await (await call(read,{method:"tools/list"})).json();
  assert.deepEqual(result.tools.map(t=>t.securitySchemes[0].scopes),[[SCOPE],[SCOPE,WRITE_SCOPE],[SCOPE,WRITE_SCOPE]]);
});
