import {McpServer} from '@modelcontextprotocol/sdk/server/mcp.js';
import {StdioServerTransport} from '@modelcontextprotocol/sdk/server/stdio.js';
import {z} from 'zod';
import {readFile} from 'node:fs/promises';
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import {join} from 'node:path';
const root=__dirname;
let backend;
function startBackend(){
  if(backend)return backend;
  const child=spawn(process.env.TASK_MONITOR_PYTHON||'python3',[join(root,'server.py'),'--child'],{stdio:['pipe','pipe','inherit']});
  backend=new Promise((resolve,reject)=>{
    child.once('error',reject);
    child.once('exit',()=>{backend=undefined;reject(new Error('Task monitor backend exited. Check Python and platforms.json.'))});
    const lines=createInterface({input:child.stdout});
    lines.once('line',line=>{
      if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(line)){child.kill();reject(new Error('Invalid backend address'));return}
      resolve(line);
    });
  });
  return backend;
}
const uri='ui://task-monitor/dashboard';
const mimeType='text/html;profile=mcp-app';
const iconSvg=(stroke)=>`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="${stroke}" stroke-linecap="round" stroke-width="1.65"><rect x="3" y="4" width="18" height="16" rx="3.5"/><path d="M7 9h10M7 12h7M7 15h4"/></svg>`;
const icons=['light','dark'].map(theme=>({theme,src:'data:image/svg+xml;base64,'+Buffer.from(iconSvg(theme==='dark'?'#ffffff':'#000000')).toString('base64'),mimeType:'image/svg+xml',sizes:['any']}));
const server=new McpServer({name:'task-monitor',title:'运算任务',version:'1.0.1',icons});
async function query(path,args){
  const origin=await startBackend();
  const options=args?{method:'POST',headers:{'Content-Type':'application/json',Origin:origin},body:JSON.stringify(args)}:{};
  const response=await fetch(origin+path,options);
  const result=await response.json();
  if(!response.ok)throw Error(result.error||'采集失败');
  return result;
}
const hints={readOnlyHint:true,destructiveHint:false};
server.registerResource('dashboard',uri,{mimeType},async()=>{
  const [html,bridge]=await Promise.all([readFile(join(root,'index.html'),'utf8'),readFile(join(root,'bridge.bundle.js'),'utf8')]);
  return {contents:[{uri,mimeType,text:html.replace('<!-- app-transport -->',()=>'<script>'+bridge.replace(/<\/script/gi,'<\\/script')+'</script>')}]};
});
server.registerTool('dashboard',{title:'运算任务',icons,description:'按计算平台展示每项任务的进度条。',inputSchema:{},annotations:hints,
  _meta:{ui:{resourceUri:uri},'openai/ui':{entrypoints:[{type:'global'}]}}},async()=>({content:[{type:'text',text:'运算任务面板'}]}));
server.registerTool('read_tasks',{title:'读取任务进度',description:'读取各平台的实际运行状态。',inputSchema:{refresh:z.boolean().optional()},annotations:hints,_meta:{ui:{visibility:['app','model']}}},async({refresh})=>{
  const data=await query('/api/state'+(refresh?'?refresh=1':''));
  return {content:[{type:'text',text:JSON.stringify(data)}],structuredContent:data};
});
server.registerTool('inspect_task',{title:'用轻量模型检查任务',description:'重新读取所选平台，再用轻量模型解释该任务的进度。',inputSchema:{platform:z.string().min(1).max(100),id:z.string().max(200)},annotations:hints,_meta:{ui:{visibility:['app']}}},async(args)=>{
  const data=await query('/api/inspect',args);
  return {content:[{type:'text',text:data.summary}],structuredContent:data};
});
server.connect(new StdioServerTransport()).catch(error=>{console.error(error);process.exitCode=1});
