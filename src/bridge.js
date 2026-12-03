import { App, applyHostStyleVariables } from '@modelcontextprotocol/ext-apps';
const app = new App({name:'运算任务',version:'1.0.0'},{},{autoResize:true});
function theme(context) {
  const vars=context?.styles?.variables || {};
  const root=document.documentElement;
  for(const key of ['--color-text-primary','--color-text-secondary','--color-background-primary','--color-background-secondary','--color-border-secondary','--font-sans']){
    root.style.removeProperty(key);
    if(vars[key] && (key==='--font-sans'||context.theme==='dark'))applyHostStyleVariables({[key]:vars[key]},root);
  }
}
app.onhostcontextchanged=()=>theme(app.getHostContext());
const ready=app.connect().then(()=>theme(app.getHostContext()));
window.taskBridge=async (name,args)=>{
  await ready;
  const result=await app.callServerTool({name,arguments:args},{timeout:130000});
  if(result.isError) throw Error(result.content?.[0]?.text||'读取失败');
  return result.structuredContent;
};
