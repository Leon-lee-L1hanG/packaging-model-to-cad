using System;
using System.IO;
using System.Collections.Generic;
using System.Diagnostics;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

class ExportScene
{
    const BindingFlags Get = BindingFlags.GetProperty;
    const BindingFlags Call = BindingFlags.InvokeMethod;

    static void Stage(string text)
    {
        Console.Error.WriteLine("STAGE\t" + text);
        Console.Error.Flush();
    }

    // A synchronous COM bind can open a modal dialog before returning its scene object.
    // Match the original path and the complete, observed read-only notice. This never
    // acknowledges missing references, write confirmations, other files, or "OK to All".
    internal static bool MatchesReadOnlyNotice(string source, string message)
    {
        if (String.IsNullOrEmpty(source) || String.IsNullOrEmpty(message) ||
            !message.StartsWith(source, StringComparison.OrdinalIgnoreCase)) return false;
        string suffix = System.Text.RegularExpressions.Regex.Replace(message.Substring(source.Length), @"\s+", "")
            .Replace('。', '.').Replace('，', ',');
        return suffix == "是只读.如果修改该文件,系统会提示将其存为不同的文件.";
    }

    internal static bool IsSingleOk(string label)
    {
        return label == "确定";
    }

    sealed class ReadOnlyPromptMonitor : IDisposable
    {
        delegate bool EnumWindow(IntPtr hwnd, IntPtr param);
        [DllImport("user32.dll")] static extern bool EnumWindows(EnumWindow callback, IntPtr param);
        [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr parent, EnumWindow callback, IntPtr param);
        [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr hwnd, StringBuilder output, int size);
        [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr hwnd, StringBuilder output, int size);
        [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hwnd, out int pid);
        [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr hwnd, uint cmd);
        [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hwnd);
        [DllImport("user32.dll")] static extern bool IsWindowEnabled(IntPtr hwnd);
        [DllImport("user32.dll")] static extern bool PostMessage(IntPtr hwnd, uint msg, IntPtr w, IntPtr l);
        readonly string source;
        readonly ManualResetEvent stop = new ManualResetEvent(false);
        readonly HashSet<IntPtr> handled = new HashSet<IntPtr>();
        readonly Thread watcher;

        static string Text(IntPtr hwnd, bool cls)
        {
            StringBuilder result = new StringBuilder(cls ? 256 : 32768);
            if (cls) GetClassName(hwnd, result, result.Capacity);
            else GetWindowText(hwnd, result, result.Capacity);
            return result.ToString();
        }

        void Scan()
        {
            EnumWindows(delegate(IntPtr dialog, IntPtr unused) {
                if (!IsWindowVisible(dialog) || !IsWindowEnabled(dialog) || handled.Contains(dialog)
                    || Text(dialog, true) != "#32770" || !Text(dialog, false).StartsWith("CAXA 3D 实体设计",
                        StringComparison.Ordinal)) return true;
                IntPtr owner = GetWindow(dialog, 4); // GW_OWNER
                int pid, ownerPid;
                GetWindowThreadProcessId(dialog, out pid);
                GetWindowThreadProcessId(owner, out ownerPid);
                if (owner == IntPtr.Zero || ownerPid != pid || IsWindowEnabled(owner)) return true;
                try {
                    using (Process server = Process.GetProcessById(pid))
                        if (!server.ProcessName.Equals("IRONCAD", StringComparison.OrdinalIgnoreCase)) return true;
                } catch (ArgumentException) { return true; }
                IntPtr ok = IntPtr.Zero;
                int matches = 0, okCount = 0;
                bool hasCancel = false, hasAll = false;
                EnumChildWindows(dialog, delegate(IntPtr control, IntPtr unusedChild) {
                    if (!IsWindowVisible(control)) return true;
                    string cls = Text(control, true), label = Text(control, false);
                    if (cls == "Static" && MatchesReadOnlyNotice(source, label)) matches++;
                    if (cls == "Button" && IsWindowEnabled(control)) {
                        if (IsSingleOk(label)) { ok = control; okCount++; }
                        if (label == "取消") hasCancel = true;
                        if (label == "确定所有") hasAll = true;
                    }
                    return true;
                }, IntPtr.Zero);
                if (matches == 1 && okCount == 1 && hasAll && hasCancel &&
                    PostMessage(ok, 0x00F5, IntPtr.Zero, IntPtr.Zero)) { // BM_CLICK on verified single button
                    handled.Add(dialog);
                    Console.Error.WriteLine("INFO\t已确认当前输入文件的只读打开提示（单次确定）。");
                    Console.Error.Flush();
                }
                return true;
            }, IntPtr.Zero);
        }

        public ReadOnlyPromptMonitor(string path)
        {
            source = path;
            Scan(); // Handles a matching dialog left pending by a preceding timed-out run.
            watcher = new Thread(delegate() {
                while (!stop.WaitOne(200)) {
                    try { Scan(); } catch (Exception e) {
                        Console.Error.WriteLine("INFO\t只读对话框检查失败：" + e.Message);
                        break;
                    }
                }
            });
            watcher.IsBackground = true;
            watcher.Start();
        }

        public void Dispose()
        {
            stop.Set();
            watcher.Join();
            stop.Dispose();
        }
    }

    static object Invoke(object instance, string name, BindingFlags flags, params object[] values)
    {
        for (int attempt = 0; ; attempt++)
        {
            try { return instance.GetType().InvokeMember(name, flags, null, instance, values); }
            catch (TargetInvocationException e)
            {
                COMException com = e.InnerException as COMException;
                if (attempt >= 40 || com == null ||
                    (com.ErrorCode != unchecked((int)0x80010001) && com.ErrorCode != unchecked((int)0x8001010A)))
                    throw new InvalidOperationException(name + ": " + e.GetBaseException().Message, e);
                Thread.Sleep(250);
            }
        }
    }

    [STAThread]
    static int Main(string[] args)
    {
        Console.OutputEncoding = new UTF8Encoding(false);
        try {
            if (args.Length != 2) throw new ArgumentException("ExportScene SOURCE.ics NEW.stp");
            string source = Path.GetFullPath(args[0]), output = Path.GetFullPath(args[1]);
            if (!File.Exists(source) || File.Exists(output) || File.Exists(output + ".stp"))
                throw new IOException("输入不存在或输出文件已存在。");
            using (var monitor = new ReadOnlyPromptMonitor(source)) {
                Stage("打开模型");
                object page = Marshal.BindToMoniker(source);
                string actual = Path.GetFullPath((string)Invoke(page, "FullName", Get));
                if (!String.Equals(actual, source, StringComparison.OrdinalIgnoreCase))
                    throw new IOException("原生软件打开了其他文件。");
                object shape = Invoke(page, "Shape", Get);
                Stage("导出 STEP");
                Invoke(shape, "Export", Call, output, 4);
                if (!File.Exists(output) && File.Exists(output + ".stp"))
                    File.Move(output + ".stp", output);
            }
            if (!File.Exists(output) || new FileInfo(output).Length < 64)
                throw new IOException("未生成 STEP。");
            return 0;
        } catch (Exception error) {
            Console.Error.WriteLine(error.GetBaseException().Message);
            return 1;
        }
    }
}
