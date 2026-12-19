using System;
using System.Linq;
using System.Drawing;
using System.Windows.Forms;
using System.Diagnostics;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Threading.Tasks;

sealed class Executor:Form {
 static readonly CultureInfo US=CultureInfo.InvariantCulture;
 static readonly string Folder=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"QuantDeskNativeMock");
 static readonly string[] Roots={"SPY","QQQ","SPX","SPXW"};
 static readonly int[] Strikes={722,620,7000,7000};
 static readonly Color Ink=Color.FromArgb(15,24,38), PanelColor=Color.FromArgb(30,46,66), Mint=Color.FromArgb(90,230,193);
 class Signal {
  public string Id=Guid.NewGuid().ToString("N"),Root,Right,Side,Price;
  public int Strike;
  public DateTime Created=DateTime.UtcNow;
  public string Expiry=DateTime.UtcNow.Date.AddDays(7).ToString("yyyy-MM-dd",US);
  public string Code {get{return Root+Expiry.Replace("-","").Substring(2)+Right[0]+(Strike*1000).ToString("D8",US);}}
  public string Column {get{return Side=="BUY TO OPEN"?"ASK":"BID";}}
  public string[] Terms(string price){return new[]{"MOCK-1",Code,Root,Expiry,Strike.ToString(US),Right,Side,"1","LIMIT",price};}
 }
 class Quote {public string Code,Column,Price,Root,Expiry,Right; public int Strike;}
 static void Require(bool ok,string why){if(!ok)throw new InvalidOperationException(why);}
 static void Validate(Signal s,HashSet<string> seen){
  decimal p;
  Require(Roots.Contains(s.Root)&&new[]{"CALL","PUT"}.Contains(s.Right)&&s.Strike>0&&s.Strike<100000,"Contract");
  Require(s.Side=="BUY TO OPEN"||s.Side=="SELL TO CLOSE","Side");
  Require(decimal.TryParse(s.Price,NumberStyles.AllowDecimalPoint,US,out p)&&p>0&&p<100000&&p.ToString("F2",US)==s.Price,"Use a positive limit with two decimals");
  Require(s.Created<=DateTime.UtcNow&&(DateTime.UtcNow-s.Created).TotalSeconds<30,"Expired");
  Require(seen.Add(s.Id),"Duplicate");
 }
 static Quote SelectQuote(Signal s,IEnumerable<Quote> book){
  var hits=book.Where(q=>q.Code==s.Code&&q.Column==s.Column).ToArray();
  Require(hits.Length==1,"Missing or duplicate quote");
  Quote h=hits[0];Require(h.Root==s.Root&&h.Strike==s.Strike&&h.Right==s.Right&&h.Expiry==s.Expiry,"Wrong contract");return h;
 }
 static Quote[] Book(Signal s){
  var book=new List<Quote>();
  foreach(int k in new[]{s.Strike-1,s.Strike,s.Strike+1})foreach(string right in new[]{"CALL","PUT"})foreach(string col in new[]{"BID","ASK"}){
   string code=s.Root+DateTime.ParseExact(s.Expiry,"yyyy-MM-dd",US).ToString("yyMMdd",US)+right[0]+(k*1000).ToString("00000000",US);
   decimal price=(right=="CALL"?1.23m:2.07m)+(col=="ASK"?0.03m:0)+(k-s.Strike)*(right=="CALL"?-0.03m:0.03m);
   book.Add(new Quote{Code=code,Column=col,Price=price.ToString("F2",US),Right=right,Strike=k,Root=s.Root,Expiry=s.Expiry});
  }return book.ToArray();
 }
 static Signal Demo(int i){int n=(i/4)%4;return new Signal{Root=Roots[n],Strike=Strikes[n],Right=i%4<2?"CALL":"PUT",Side=i%2==0?"BUY TO OPEN":"SELL TO CLOSE",Price=(1.10m+(i%10)*0.01m).ToString("F2",US)};}
 static void Reject(Action a){try{a();}catch(InvalidOperationException){return;}throw new Exception("Expected rejection");}
 static void Test(){
  var seen=new HashSet<string>();var data=new List<double>();
  for(int i=0;i<300;i++){
   var sw=Stopwatch.StartNew();Signal s=Demo(i);Validate(s,seen);var b=Book(s);var q=SelectQuote(s,b);
   Require(q.Column==(i%2==0?"ASK":"BID")&&q.Price==new[]{"1.26","1.23","2.10","2.07"}[i%4],"Mapping");
   data.Add(sw.Elapsed.TotalMilliseconds);
   Reject(()=>Validate(s,seen));Reject(()=>SelectQuote(s,b.Concat(new[]{q})));Reject(()=>SelectQuote(s,b.Where(x=>x!=q)));
  }
  Signal bad=Demo(0);bad.Created=DateTime.UtcNow.AddMinutes(-1);Reject(()=>Validate(bad,seen));
  bad=Demo(1);bad.Side="UNKNOWN";Reject(()=>Validate(bad,seen));
  bad=Demo(2);bad.Price="1.2";Reject(()=>Validate(bad,seen));
  File.WriteAllText("selftest.txt","300 synthetic routing tests, 903 expected rejections passed. Logic only. "+Stats(data));
 }
 static string Stats(List<double> v){var a=v.OrderBy(x=>x).ToArray();return string.Format(US,"N {0}   mean {1:F3}   P50 {2:F3}   P90 {3:F3}   P95 {4:F3}   P99 {5:F3}   max {6:F3} ms",a.Length,a.Average(),a[(int)Math.Ceiling(a.Length*.5)-1],a[(int)Math.Ceiling(a.Length*.9)-1],a[(int)Math.Ceiling(a.Length*.95)-1],a[(int)Math.Ceiling(a.Length*.99)-1],a.Last());}
 [STAThread] static int Main(string[] args){
  try{if(args.Length==1&&args[0]=="--self-test"){Test();return 0;}
  Application.EnableVisualStyles();Directory.CreateDirectory(Folder);Application.Run(new Executor());return 0;}
  catch(Exception ex){if(args.Length==0)MessageBox.Show(ex.Message);else File.WriteAllText("failure.txt",ex.ToString());return 1;}
 }
 ComboBox roots,rights,sides; TextBox limit;Label info,summary,signal;ListBox log;
 TextBox[] fields=new TextBox[10];Button[] quotes=new Button[12];Button single,batch;
 HashSet<string> seenIds=new HashSet<string>();bool running,cancelled;Quote pending;int clicks;
 T Add<T>(T c,string title,int x,int y,int w,int h) where T:Control{
  c.SetBounds(x,y,w,h);c.Text=title;c.BackColor=PanelColor;c.ForeColor=Color.White;c.Font=new Font("Segoe UI",10);
  Controls.Add(c);return c;
 }
 Label Caption(string t,int x,int y,int w){var l=Add(new Label(),t,x,y,w,26);l.BackColor=Ink;l.ForeColor=Mint;return l;}
 ComboBox Pick(string[] vals,int x,int w){var c=Add(new ComboBox(),"",x,92,w,30);c.DropDownStyle=ComboBoxStyle.DropDownList;c.Items.AddRange(vals);c.SelectedIndex=0;return c;}
 Executor(){
  Text="Quant Desk Native Executor | Isolated mock";BackColor=Ink;ClientSize=new Size(1000,740);FormBorderStyle=FormBorderStyle.FixedSingle;MaximizeBox=false;StartPosition=FormStartPosition.CenterScreen;KeyPreview=true;
  Caption("QUANT DESK     /     NATIVE EXECUTOR      •      OFFLINE MOCK ONLY      •      REAL ORDERS DISABLED",22,18,850);
  Caption("Underlying",22,66,115);Caption("Contract",150,66,120);Caption("Instruction",282,66,160);Caption("Signal limit",475,66,100);
  roots=Pick(Roots,22,115);rights=Pick(new[]{"CALL","PUT"},150,118);sides=Pick(new[]{"BUY TO OPEN","SELL TO CLOSE"},282,180);
  limit=Add(new TextBox(),"1.20",475,92,90,30);
  single=Add(new Button(),"Run one",580,87,112,36);batch=Add(new Button(),"300 trials",700,87,120,36);
  var stop=Add(new Button(),"STOP  /  Esc",830,87,145,36);stop.BackColor=Color.DarkRed;
  stop.Click+=(a,b)=>Halt();KeyDown+=(a,b)=>{if(b.KeyCode==Keys.Escape)Halt();};Deactivate+=(a,b)=>{if(running)Halt();};
  signal=Caption("Local synthetic signals only. Choose a side and limit, then run one.",22,140,960);
  string[] cols={"Call BID","Call ASK","Put BID","Put ASK"};
  for(int i=0;i<4;i++)Caption(cols[i],155+i*205,180,190);
  for(int i=0;i<12;i++){var btn=quotes[i]=Add(new Button(),"-",155+i%4*205,206+i/4*38,190,34);btn.Enabled=false;btn.Click+=OpenDraft;}
  for(int i=0;i<3;i++)Caption("Strike",22,212+i*38,125).Name="row"+i;
  string[] labels={"Account","Contract code","Root","Expiration","Strike","Right","Side","Quantity","Type","Draft limit"};
  for(int i=0;i<10;i++){int x=22+i%5*193,y=335+i/5*64;Caption(labels[i],x,y,184);fields[i]=Add(new TextBox(),"",x,y+25,184,28);fields[i].ReadOnly=true;fields[i].Font=new Font("Segoe UI",9);}
  info=Caption("Idle   /   Esc stops the current run",22,472,960);summary=Caption("Timing includes local UI updates and readback.",22,500,965);
  log=Add(new ListBox(),"",22,532,953,155);log.HorizontalScrollbar=true;
  Add(new Button(),"Open results folder",22,693,210,35).Click+=(a,b)=>{if(!running)Process.Start("explorer.exe",Folder);};
  Caption("No browser connection, brokerage credentials or order route.",250,700,720);
  single.Click+=async(a,b)=>await Run(1);batch.Click+=async(a,b)=>await Run(300);
  FormClosing+=(a,b)=>{if(running){Halt();b.Cancel=true;}};
 }
 void Halt(){cancelled=true;pending=null;info.Text="Stopped. Review the last draft before restarting.";}
 void Guard(){Require(!cancelled&&running&&ActiveForm==this&&ContainsFocus,"Stopped or focus lost");}
 void OpenDraft(object sender,EventArgs e){
  var b=(Button)sender;var q=(Quote)b.Tag;
  if(cancelled||!running||ActiveForm!=this||pending==null||q!=pending||clicks!=0||b.Text!=q.Price){Halt();return;}
  clicks++;pending=null;
  string[] actual={"MOCK-1",q.Code,q.Root,q.Expiry,q.Strike.ToString(US),q.Right,q.Column=="ASK"?"BUY TO OPEN":"SELL TO CLOSE","1","LIMIT",q.Price};
  for(int i=0;i<10;i++)fields[i].Text=actual[i];
 }
 async Task Run(int count){
  if(running)return;running=true;cancelled=false;single.Enabled=batch.Enabled=false;roots.Enabled=rights.Enabled=sides.Enabled=limit.Enabled=false;
  var times=new List<double>();string path=Path.Combine(Folder,"trial-"+Guid.NewGuid().ToString("N")+".csv");
  try{
   File.WriteAllText(path,"utc,id,code,side,column,quote,limit,validate_ms,match_ms,click_ms,edit_ms,verify_ms,total_ms,outcome\r\n");
   Focus();ActiveControl=log;
   for(int j=0;j<count;j++){
    await Task.Delay(25);Guard();
    var sw=Stopwatch.StartNew();var s=count==1?new Signal{Root=roots.Text,Strike=Strikes[roots.SelectedIndex],Right=rights.Text,Side=sides.Text,Price=limit.Text}:Demo(j);
    Validate(s,seenIds);double v=sw.Elapsed.TotalMilliseconds;
    foreach(var f in fields)f.Clear();
    signal.Text=s.Code+"    "+s.Side+"     1    LIMIT    "+s.Price+"    /    Select "+s.Column;
    var book=Book(s);for(int i=0;i<12;i++){quotes[i].Tag=book[i];quotes[i].Text=book[i].Price;quotes[i].BackColor=PanelColor;quotes[i].Enabled=false;Controls["row"+i/4].Text=book[i].Strike.ToString(US);}
    var q=SelectQuote(s,quotes.Select(x=>(Quote)x.Tag));var btn=quotes.Single(x=>x.Tag==q);btn.BackColor=Color.Teal;
    double m=sw.Elapsed.TotalMilliseconds;Guard();clicks=0;pending=q;btn.Enabled=true;btn.PerformClick();btn.Enabled=false;
    double c=sw.Elapsed.TotalMilliseconds;Guard();Require(clicks==1&&fields.Select(x=>x.Text).SequenceEqual(s.Terms(q.Price)),"Wrong opening ticket");
    var price=fields[9];price.ReadOnly=false;try{Require(price.Focus()&&price.Focused,"Limit focus");price.SelectAll();Require(price.SelectedText==q.Price,"Limit selection");Guard();price.SelectedText=s.Price;}finally{price.ReadOnly=true;}
    double d=sw.Elapsed.TotalMilliseconds;Refresh();Guard();Require(fields.Select(x=>x.Text).SequenceEqual(s.Terms(s.Price)),"Readback");
    double t=sw.Elapsed.TotalMilliseconds;times.Add(t);
    File.AppendAllText(path,string.Format(US,"{0:o},{1},{2},{3},{4},{5},{6},{7:F4},{8:F4},{9:F4},{10:F4},{11:F4},{12:F4},VERIFIED\r\n",DateTime.UtcNow,s.Id,s.Code,s.Side,q.Column,q.Price,s.Price,v,m-v,c-m,d-c,t-d,t));
    log.Items.Insert(0,string.Format(US,"{0}   {1}    {2} {3}    limit {4}    verified   {5:F2} ms",j+1,s.Code,q.Column,q.Price,s.Price,t));summary.Text=Stats(times);info.Text="Verified "+times.Count+" / "+count;
   }
  }catch(Exception e){Halt();info.Text="Stopped after "+times.Count+"   "+e.Message;try{File.AppendAllText(path,DateTime.UtcNow.ToString("o")+",,,,,,,,,,,,,STOPPED\r\n");}catch{}}
  finally{running=false;pending=null;single.Enabled=batch.Enabled=roots.Enabled=rights.Enabled=sides.Enabled=limit.Enabled=true;foreach(var b in quotes)b.Enabled=false;}
 }
}
