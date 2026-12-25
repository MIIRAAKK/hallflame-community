using System;
using System.Diagnostics;
using System.IO;
using System.Threading.Tasks;
using System.Windows.Forms;
using System.Drawing;
[assembly: System.Reflection.AssemblyTitle("Hallflame Community")]
[assembly: System.Reflection.AssemblyVersion("0.2.0.1")]
class Launcher : Form {
 readonly string root=AppDomain.CurrentDomain.BaseDirectory;
 readonly TextBox log = new TextBox();
 readonly Label heading = new Label();
 string Marker { get {return Path.Combine(root,".beta","setup-complete-v1");} }
 string Python { get {return Path.Combine(root,".beta","venv","Scripts","python.exe");} }
 string Node { get {return Path.Combine(root,"node-v24.24.0-win-x64","node.exe");} }
 [STAThread] static void Main() {
  Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false);
  Application.Run(new Launcher());
 }
 public Launcher(){
  Text="Hallflame Community"; Size=new Size(650,425); MinimumSize=new Size(540,360); BackColor=Color.White; StartPosition=FormStartPosition.CenterScreen;
  heading.Text="Preparing Hallflame"; heading.Font=new Font("Segoe UI",15,FontStyle.Bold); heading.ForeColor=Color.FromArgb(185,67,22); heading.Dock=DockStyle.Top; heading.Height=55; heading.Padding=new Padding(12);
  log.Dock=DockStyle.Fill; log.Multiline=true;log.ReadOnly=true;log.ScrollBars=ScrollBars.Vertical;log.Font=new Font("Consolas",10);log.BackColor=Color.White;
  Controls.Add(log);Controls.Add(heading);
  Shown += async delegate { await ActivateApp(); };
 }
 void Append(string s){if(s==null)return; if(InvokeRequired){try{BeginInvoke((Action<string>)Append,s);}catch(InvalidOperationException){}return;}log.AppendText(s+Environment.NewLine);}
 string Quote(string s){return "\""+s+"\"";}
 Task Run(string file,string args,string cwd){
  return Task.Run(delegate {
   var si=new ProcessStartInfo(file,args){WorkingDirectory=cwd,UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true};
   si.EnvironmentVariables.Remove("PYTHONPATH"); si.EnvironmentVariables.Remove("PYTHONHOME"); si.EnvironmentVariables["PYTHONNOUSERSITE"]="1";
   si.EnvironmentVariables["PIP_CONFIG_FILE"]="NUL"; si.EnvironmentVariables.Remove("PIP_INDEX_URL"); si.EnvironmentVariables.Remove("PIP_EXTRA_INDEX_URL");
   using(var p=new Process()){p.StartInfo=si;p.OutputDataReceived+=(s,e)=>Append(e.Data);p.ErrorDataReceived+=(s,e)=>Append(e.Data);p.Start();p.BeginOutputReadLine();p.BeginErrorReadLine();p.WaitForExit();if(p.ExitCode!=0)throw new Exception(Path.GetFileName(file)+" failed: "+p.ExitCode);}
  });
 }
 async Task ActivateApp(){
  try{
   if(!File.Exists(Python)||!File.Exists(Node)) throw new Exception("Extract the entire ZIP before starting Hallflame.");
   if(!File.Exists(Marker)){
    Append("First launch installs public dependencies from PyPI and npm. Internet required. No account data is downloaded.");
    await Run(Python,"-I -m pip install --disable-pip-version-check --index-url https://pypi.org/simple --timeout 60 --retries 4 --upgrade --target "+Quote(Path.Combine(root,".beta","island-libs"))+" -r "+Quote(Path.Combine(root,"portable-requirements.txt")),root);
    string bridge=Path.Combine(root,"bridge");
    string npm=Path.Combine(root,"node-v24.24.0-win-x64","node_modules","npm","bin","npm-cli.js");
    if(!File.Exists(npm))throw new Exception("Node npm runtime missing.");
    await Run(Node,Quote(npm)+" ci --ignore-scripts --registry=https://registry.npmjs.org/",bridge);
    await Run(Node,Quote(Path.Combine(bridge,"node_modules","typescript","bin","tsc"))+" -p tsconfig.json",bridge);
    await Run(Python,"-I -B -c "+Quote("import PySide6.QtWidgets, google.genai, numpy, sounddevice, openai, anyascii, rapidfuzz, websockets"),root);
    File.WriteAllText(Marker,"ready");
   }
   heading.Text="Starting Hallflame";
   var start=new ProcessStartInfo(Path.Combine(Path.GetDirectoryName(Python),"pythonw.exe"),"-I -B "+Quote(Path.Combine(root,"bridge","control-center.py"))){UseShellExecute=false,WorkingDirectory=root,CreateNoWindow=true};
   start.EnvironmentVariables.Remove("PYTHONPATH"); start.EnvironmentVariables.Remove("PYTHONHOME");
   Process.Start(start);Close();
  }catch(Exception e){heading.Text="Setup could not finish";Append(e.Message);Append("Close and reopen Hallflame.exe to retry. Do not disable your antivirus.");}
 }
}