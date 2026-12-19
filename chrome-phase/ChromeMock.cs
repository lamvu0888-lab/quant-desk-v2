using System;
using System.IO;
using System.Text;
using System.Runtime.InteropServices;
using System.Diagnostics;
using System.Net;
using System.Threading;
using System.Windows.Automation;
using System.Text.RegularExpressions;
using System.Collections.Generic;
using System.Linq;

class ChromeMock {
 const string Origin="http://127.0.0.1:8776";
 static string secret=Guid.NewGuid().ToString("N"), title="QD Isolated Mock "+secret.Substring(0,12);
 static long seq,deadline; static string code,col;static IntPtr window;static int pid; static int launched;
 static volatile bool stopped;
 [DllImport("user32.dll")]static extern bool SetProcessDPIAware();
 [DllImport("user32.dll")]static extern IntPtr GetForegroundWindow();
 [DllImport("user32.dll")]static extern short GetAsyncKeyState(int key);
 [DllImport("user32.dll")]static extern bool SetCursorPos(int x,int y);
 [DllImport("user32.dll")]static extern void mouse_event(uint f,uint x,uint y,uint d,UIntPtr extra);
 [DllImport("user32.dll")]static extern void keybd_event(byte key,byte scan,uint flags,UIntPtr extra);
 [DllImport("user32.dll",CharSet=CharSet.Unicode)]static extern int GetWindowText(IntPtr h,StringBuilder text,int count);
 [DllImport("user32.dll")]static extern uint GetWindowThreadProcessId(IntPtr h,out int id);
 static void Must(bool v,string msg){if(!v)throw new Exception(msg);}
 static long Now(){return (DateTime.UtcNow.Ticks-621355968000000000L)/10000;}
 static void Guard(){
  int id;var t=new StringBuilder(512);GetWindowText(window,t,512);GetWindowThreadProcessId(window,out id);
  Must(!stopped&&Now()<deadline&&GetForegroundWindow()==window&&id==pid&&t.ToString().StartsWith(title,StringComparison.Ordinal),"Focus, identity or deadline");
  foreach(int k in new[]{16,17,18,27,91,92})Must(GetAsyncKeyState(k)>=0,"Stop or modifier");
 }
 static bool Same(AutomationElement a,AutomationElement b){return a!=null&&b!=null&&Automation.Compare(a,b);}
 static AutomationElement Find(AutomationElement parent,ControlType type,string name){
  var set=parent.FindAll(TreeScope.Descendants,new AndCondition(new PropertyCondition(AutomationElement.ControlTypeProperty,type),new PropertyCondition(AutomationElement.NameProperty,name)));
  Must(set.Count==1&&set[0].Current.IsEnabled&&!set[0].Current.IsOffscreen,"Missing, disabled or ambiguous "+name);
  return set[0];
 }
 static void Step(string body){
  var a=body.Split('|');Must(a.Length==6&&long.Parse(a[0])==seq+1,"Sequence");
  int n=(int)(seq%4);string op=a[1];Must(op==new[]{"QUOTE","FIELD","PRICE","BLUR"}[n],"Phase");
  Must(Regex.IsMatch(a[2],@"\A(SPY|QQQ|SPXW|SPX)[0-9]{6}[CP][0-9]{8}\z")&&(a[3]=="Ask"||a[3]=="Bid"),"Contract");
  if(n==0){code=a[2];col=a[3];deadline=long.Parse(a[5]);Must(deadline<=Now()+30000,"TTL");}
  Must(a[2]==code&&a[3]==col&&deadline==long.Parse(a[5]),"Changed");
  if(window==IntPtr.Zero){window=GetForegroundWindow();GetWindowThreadProcessId(window,out pid);Must(pid==launched&&Process.GetProcessById(pid).ProcessName=="chrome","Chrome only");}
  Guard();
  var doc=Find(AutomationElement.FromHandle(window),ControlType.Document,title);
  var item=Find(doc,n==0?ControlType.Button:ControlType.Edit,n==0?col+" premium "+code:"Limit Price");
  Guard();
  if(n<2){
   Must(a[4]=="","Unexpected parameter");
   var rect=item.Current.BoundingRectangle;var point=new System.Windows.Point(Math.Round(rect.X+rect.Width/2),Math.Round(rect.Y+rect.Height/2));
   Must(rect.Width>4&&rect.Height>4&&SetCursorPos((int)point.X,(int)point.Y),"Pointer");
   Thread.Sleep(15);Must(Same(AutomationElement.FromPoint(point),item),"Obstructed");
   Guard();mouse_event(2,0,0,0,UIntPtr.Zero);mouse_event(4,0,0,0,UIntPtr.Zero);
  }else{
   Must(n==2?Regex.IsMatch(a[4],@"\A(0|[1-9][0-9]{0,4})\.[0-9]{2}\z")&&a[4]!="0.00":a[4]=="","Price");
   foreach(char ch in n==2?a[4]:"\t"){
    Must(Same(AutomationElement.FocusedElement,item)&&item.Current.HasKeyboardFocus,"Field focus");Guard();
    byte vk=ch=='\t'?(byte)9:ch=='.'?(byte)190:(byte)ch;
    keybd_event(vk,0,0,UIntPtr.Zero);keybd_event(vk,0,2,UIntPtr.Zero);Thread.Sleep(16);
   }
  }
  Thread.Sleep(40);Guard();seq++;
 }
 static void Serve(HttpListenerContext ctx){
  var r=ctx.Request;var w=ctx.Response;
  try{
   Must(r.UserHostName=="127.0.0.1:8776"&&IPAddress.IsLoopback(r.RemoteEndPoint.Address),"Loopback");
   var path=r.RawUrl;
   byte[] data;
   if(r.HttpMethod=="POST"&&path=="/step"){
    if(r.Headers["Origin"]!=Origin||r.Headers["X-QD"]!=secret||r.ContentLength64<1||r.ContentLength64>200){w.StatusCode=403;return;}
    try{using(var sr=new StreamReader(r.InputStream)){Step(sr.ReadToEnd());}data=Encoding.ASCII.GetBytes("OK");}
    catch(Exception e){stopped=true;Console.WriteLine("STOPPED "+e.Message);w.StatusCode=409;return;}
   }else{
    if(r.HttpMethod!="GET"||!new[]{"/","/terminal.css","/terminal.js","/driver.js","/flow.js","/observer.js","/pad-intent.js"}.Contains(path)){w.StatusCode=404;return;}
    data=File.ReadAllBytes(Path.Combine("web",path=="/"?"index.html":path.Substring(1)));
    w.ContentType=(path=="/"?"text/html":path.EndsWith(".css")?"text/css":"text/javascript")+"; charset=utf-8";
   }
   w.Headers["Content-Security-Policy"]="default-src 'self'; connect-src 'self' ws://127.0.0.1:8769; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'";
   w.Headers["Cache-Control"]="no-store";w.ContentLength64=data.Length;w.OutputStream.Write(data,0,data.Length);
  }finally{w.Close();}
 }
 [STAThread]static int Main(){
  try{
   SetProcessDPIAware();Directory.SetCurrentDirectory(AppDomain.CurrentDomain.BaseDirectory);
   string chrome=new[]{Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86),Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData)}.Select(x=>Path.Combine(x,@"Google\Chrome\Application\chrome.exe")).First(File.Exists);
   using(var listener=new HttpListener()){
    listener.Prefixes.Add(Origin+"/");listener.Start();
    Console.WriteLine("QD Native Chrome MOCK ONLY. Esc halts input. Close console to exit. No broker or submission.");
    new Thread(()=>{while(!stopped){if(GetAsyncKeyState(27)<0)stopped=true;Thread.Sleep(10);}}){IsBackground=true}.Start();
    string folder=Path.Combine(Path.GetTempPath(),"QDMock-"+Guid.NewGuid().ToString("N"));
    Console.WriteLine("Isolated Chrome profile: "+folder);
    launched=Process.Start(chrome,"--user-data-dir=\""+folder+"\" --no-first-run --start-maximized --app="+Origin+"/#"+secret).Id;
    while(true){var ctx=listener.GetContext();try{Serve(ctx);}catch(Exception e){stopped=true;Console.WriteLine(e.Message);}}
   }
  }catch(Exception e){Console.WriteLine(e.Message);return 1;}
 }
}
