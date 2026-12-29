if ($env:GITHUB_ACTIONS -cne 'true' -or $env:RUNNER_ENVIRONMENT -cne 'github-hosted' -or
    $env:GITHUB_REF -cne 'refs/heads/real-windows-test') { throw 'Hosted VM required' }
$ErrorActionPreference = 'Stop'
# Two hidden, test-owned sibling programs. Only the game presents, using software rendering.
$code = @'
using System;
using System.Threading;
using System.Runtime.InteropServices;
using System.Windows.Forms;
class Fixture {
    [StructLayout(LayoutKind.Sequential)] struct Desc {
        public uint width,height,num,den,format,scan,scaling,count,quality,usage,buffers;
        public IntPtr window;
        public uint windowed,effect,flags;
    }
    [DllImport("d3d11.dll")]
    static extern int D3D11CreateDeviceAndSwapChain(IntPtr adapter, uint driver, IntPtr soft,
        uint flags, IntPtr levels, uint n, uint sdk, ref Desc desc, out IntPtr chain,
        out IntPtr device, out uint level, out IntPtr context);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    delegate int Present(IntPtr chain, uint interval, uint flags);
    static void Main(string[] args) {
        if (args.Length > 0) {
            using (var form = new Form()) {
                var desc = new Desc { width=320, height=200, den=1, format=28, count=1,
                    usage=32, buffers=1, window=form.Handle, windowed=1 };
                IntPtr chain, device, context;
                uint level;
                if (D3D11CreateDeviceAndSwapChain(IntPtr.Zero,5,IntPtr.Zero,0,IntPtr.Zero,
                    0,7,ref desc,out chain,out device,out level,out context) == 0) {
                    var fn = Marshal.ReadIntPtr(Marshal.ReadIntPtr(chain),8*IntPtr.Size);
                    var present = (Present)Marshal.GetDelegateForFunctionPointer(fn,typeof(Present));
                    for (int i=0;i<6500;i++) {
                        if (present(chain,0,0)<0) break;
                        if (i==0) System.IO.File.WriteAllText("present.ready","ok");
                        Application.DoEvents();
                        Thread.Sleep(15);
                    }
                }
            }
        }
        Thread.Sleep(120000);
    }
}
'@
New-Item -ItemType Directory KilnTestGame,KilnTestWorker | Out-Null
Add-Type -TypeDefinition $code -ReferencedAssemblies System.Windows.Forms,System.Drawing -OutputAssembly "$PWD\KilnTestGame\KilnTestGame.exe" -OutputType WindowsApplication
Copy-Item .\KilnTestGame\KilnTestGame.exe .\KilnTestWorker\KilnTestWorker.exe
$game = Start-Process .\KilnTestGame\KilnTestGame.exe -ArgumentList 'present' -PassThru -WindowStyle Hidden
$worker = Start-Process .\KilnTestWorker\KilnTestWorker.exe -PassThru -WindowStyle Hidden
"KilnTestGame=$($game.Id)" | Out-File $env:GITHUB_ENV -Encoding ascii -Append
"KilnTestWorker=$($worker.Id)" | Out-File $env:GITHUB_ENV -Encoding ascii -Append
