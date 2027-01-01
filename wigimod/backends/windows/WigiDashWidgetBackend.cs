// WigiMod Windows widget adapter for WigiDash Manager (WigiDashWidgetFramework, net472/WPF).
//
// The DLL is a thin native adapter: it runs the unchanged Python/Cairo WigiMod
// engine as a child process (bundled under <widget>\engine\python.exe, or the
// system Python when developing), streams 1016x592 BGRA frames from its stdout,
// forwards ClickEvent gestures and HWiNFO sensors to the engine, and exposes
// the WigiMod dashboard as a 5x4 WigiDash Manager widget.  No USB code runs in
// this process, so it never conflicts with WigiDash Manager.

using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Controls;
using WigiDashWidgetFramework;
using WigiDashWidgetFramework.WidgetUtility;

namespace WigiMod.Windows
{
    /// <summary>IWidgetObject: widget definition, preview and instance factory.</summary>
    public sealed class WigiModWidget : IWidgetObject
    {
        public static readonly Guid WidgetGuid = new Guid("7d2e2b7e-6f6e-4d1e-9f2a-3a6c1f0b9a11");

        private readonly Dictionary<Guid, WigiModInstance> _instances = new Dictionary<Guid, WigiModInstance>();
        private Bitmap _thumbnail;
        private string _resourcePath = "";

        public Guid Guid => WidgetGuid;
        public string Name => "WigiMod";
        public string Author => "WigiMod";
        public string Website => "https://github.com/GuestyMC/wigimod";
        public string Description => "Metro live-tile dashboard: CPU, GPU, RAM, network, clock, browser, weather, RSS and now playing";
        public Version Version => typeof(WigiModWidget).Assembly.GetName().Version ?? new Version(1, 0, 0, 0);
        public SdkVersion TargetSdk => SdkVersion.Version_1;
        public List<WidgetSize> SupportedSizes { get; } = new List<WidgetSize> { new WidgetSize(5, 4) };
        public IWidgetManager WidgetManager { get; set; }
        public string LastErrorMessage { get; set; } = "";

        public Bitmap WidgetThumbnail => GetWidgetPreview(new WidgetSize(5, 4));
        public Bitmap PreviewImage => GetWidgetPreview(new WidgetSize(5, 4));

        public string ResourcePath => _resourcePath;
        internal string AssetDir
        {
            get
            {
                if (!string.IsNullOrEmpty(_resourcePath) && Directory.Exists(_resourcePath))
                    return _resourcePath;
                try
                {
                    string loc = typeof(WigiModWidget).Assembly.Location;
                    if (!string.IsNullOrEmpty(loc))
                        return Path.GetDirectoryName(loc) ?? "";
                }
                catch { }
                return AppDomain.CurrentDomain.BaseDirectory ?? "";
            }
        }

        public Bitmap GetWidgetPreview(WidgetSize widgetSize)
        {
            Size size = widgetSize.ToSize();
            try
            {
                string asset = Path.Combine(AssetDir, "preview_5x4.png");
                if (File.Exists(asset))
                {
                    using (Bitmap src = new Bitmap(asset))
                    {
                        if (src.Width == size.Width && src.Height == size.Height)
                            return new Bitmap(src);
                        Bitmap scaled = new Bitmap(size.Width, size.Height, PixelFormat.Format32bppRgb);
                        using (Graphics g = Graphics.FromImage(scaled))
                        {
                            g.InterpolationMode = System.Drawing.Drawing2D.InterpolationMode.HighQualityBicubic;
                            g.DrawImage(src, 0, 0, size.Width, size.Height);
                        }
                        return scaled;
                    }
                }
            }
            catch { }
            Bitmap bmp = new Bitmap(Math.Max(1, size.Width), Math.Max(1, size.Height), PixelFormat.Format32bppRgb);
            using (Graphics g = Graphics.FromImage(bmp))
            {
                g.Clear(Color.Black);
                int gap = 6;
                int tw = Math.Max(1, (size.Width - 120 - gap) / 2);
                int th = Math.Max(1, (size.Height - 80 - gap) / 2);
                using (SolidBrush b = new SolidBrush(Color.FromArgb(0x00, 0x50, 0xEF)))
                {
                    g.FillRectangle(b, 60, 60, tw, th);
                    g.FillRectangle(b, 60 + tw + gap, 60, tw, th);
                    g.FillRectangle(b, 60, 60 + th + gap, tw, th);
                    g.FillRectangle(b, 60 + tw + gap, 60 + th + gap, tw, th);
                }
                using (Font f = new Font(FontFamily.GenericSansSerif, Math.Max(12f, size.Height / 14f)))
                    g.DrawString("WigiMod", f, Brushes.White, 24, 18);
            }
            return bmp;
        }

        public WidgetError Load(string ResourcePath)
        {
            _resourcePath = ResourcePath ?? "";
            LastErrorMessage = "";
            try
            {
                // Make sure the default config exists so the bridge can start
                // before the user opens settings.
                BridgeEnvironment.EnsureConfig(AssetDir, BridgeEnvironment.FindEngineDir(AssetDir));
            }
            catch (Exception ex)
            {
                LastErrorMessage = ex.Message;
            }
            return WidgetError.NO_ERROR;
        }

        public WidgetError Unload()
        {
            foreach (WigiModInstance inst in _instances.Values.ToList())
            {
                try { inst.Dispose(); } catch { }
            }
            _instances.Clear();
            if (_thumbnail != null)
            {
                _thumbnail.Dispose();
                _thumbnail = null;
            }
            return WidgetError.NO_ERROR;
        }

        public IWidgetInstance CreateWidgetInstance(WidgetSize widgetSize, Guid instanceGuid)
        {
            if (widgetSize == null || widgetSize.Width != 5 || widgetSize.Height != 4)
                return null;
            WigiModInstance inst;
            if (_instances.TryGetValue(instanceGuid, out inst))
            {
                try { inst.Dispose(); } catch { }
            }
            inst = new WigiModInstance(this, widgetSize, instanceGuid);
            _instances[instanceGuid] = inst;
            return inst;
        }

        public bool RemoveWidgetInstance(Guid instanceGuid)
        {
            WigiModInstance inst;
            if (!_instances.TryGetValue(instanceGuid, out inst))
                return false;
            _instances.Remove(instanceGuid);
            try { inst.Dispose(); } catch { }
            return true;
        }
    }

    /// <summary>
    /// IWidgetInstance: bridges frames/clicks/sensors to the Python engine.
    /// Coordinates from the framework are in the 1016x592 active area; adding
    /// the 4 px active inset maps them to the 1024x600 logical canvas.
    /// </summary>
    public sealed class WigiModInstance : IWidgetInstance, IWidgetInstanceWithRemoval
    {
        private const int Inset = 4;
        private const int ActiveWidth = 1016;
        private const int ActiveHeight = 592;

        private readonly BridgeClient _bridge;
        private readonly ConcurrentDictionary<Guid, SensorItem> _watching = new ConcurrentDictionary<Guid, SensorItem>();
        private readonly ConcurrentDictionary<Guid, string> _fieldByGuid = new ConcurrentDictionary<Guid, string>();
        private readonly ConcurrentDictionary<string, double> _latest = new ConcurrentDictionary<string, double>();
        private volatile bool _disposed;

        public event WidgetUpdatedEventHandler WidgetUpdated;

        public WigiModInstance(IWidgetObject owner, WidgetSize size, Guid guid)
        {
            WidgetObject = owner;
            WidgetSize = size;
            Guid = guid;

            string baseDir = (owner as WigiModWidget)?.AssetDir ?? AppDomain.CurrentDomain.BaseDirectory;
            _bridge = new BridgeClient(WidgetManager, baseDir, ActiveWidth, ActiveHeight);
            _bridge.FrameReady += OnFrame;
            _bridge.Log += OnBridgeLog;
            _bridge.Start();

            try
            {
                if (WidgetManager != null)
                {
                    WidgetManager.SensorUpdated += OnSensorUpdated;
                    SubscribeSensors();
                }
            }
            catch (Exception ex)
            {
                OnBridgeLog("sensor subscription failed: " + ex.Message);
            }
        }

        public IWidgetObject WidgetObject { get; }
        public Guid Guid { get; }
        public WidgetSize WidgetSize { get; }
        private IWidgetManager WidgetManager => WidgetObject?.WidgetManager;

        public void RequestUpdate()
        {
            if (!_disposed) _bridge.SendControl("{\"type\":\"request_frame\"}");
        }

        public void ClickEvent(ClickType click_type, int x, int y)
        {
            if (_disposed) return;
            int lx = x + Inset;
            int ly = y + Inset;
            switch (click_type)
            {
                case ClickType.Single:
                    _bridge.SendEvent("tap", lx, ly);
                    break;
                case ClickType.Long:
                    _bridge.SendEvent("long_press", lx, ly);
                    break;
                case ClickType.SwipeLeft:
                    _bridge.SendEvent("swipe_left", lx, ly);
                    break;
                case ClickType.SwipeRight:
                    _bridge.SendEvent("swipe_right", lx, ly);
                    break;
                case ClickType.SwipeUp:
                    _bridge.SendEvent("scroll_down", lx, ly);
                    break;
                case ClickType.SwipeDown:
                    _bridge.SendEvent("scroll_up", lx, ly);
                    break;
                default:
                    // Double/None: WigiMod is single-tap; ignore safely.
                    break;
            }
        }

        public UserControl GetSettingsControl()
        {
            return new WigiModSettingsControl(this, _bridge, WidgetManager);
        }

        public void EnterSleep()
        {
            if (!_disposed) _bridge.SendControl("{\"type\":\"sleep\"}");
        }

        public void ExitSleep()
        {
            if (_disposed) return;
            _bridge.SendControl("{\"type\":\"wake\"}");
            RequestUpdate();
        }

        public void OnRemove() => Dispose();

        public void Dispose()
        {
            if (_disposed) return;
            _disposed = true;
            try
            {
                if (WidgetManager != null) WidgetManager.SensorUpdated -= OnSensorUpdated;
            }
            catch { }
            foreach (SensorItem item in _watching.Values)
            {
                try { WidgetManager?.RemoveMonitoringItem(item); } catch { }
            }
            _watching.Clear();
            _bridge.FrameReady -= OnFrame;
            _bridge.Log -= OnBridgeLog;
            try { _bridge.Dispose(); } catch { }
        }

        private void OnFrame(Bitmap bitmap)
        {
            if (_disposed || bitmap == null) return;
            try
            {
                // The framework's WidgetUpdatedEventArgs clones the bitmap, so
                // the temporary frame can be disposed right after the event.
                var args = new WidgetUpdatedEventArgs { Offset = new Point(0, 0), WidgetBitmap = bitmap };
                WidgetUpdated?.Invoke(this, args);
            }
            catch { }
        }

        private void OnBridgeLog(string line)
        {
            if (string.IsNullOrEmpty(line) || _disposed) return;
            try
            {
                WidgetManager?.WriteLogMessage(this, LogLevel.INFO, line, line);
            }
            catch { }
        }

        private void SubscribeSensors()
        {
            IWidgetManager mgr = WidgetManager;
            if (mgr == null) return;
            List<SensorItem> list;
            try { list = mgr.GetSensorList(); }
            catch { return; }
            if (list == null) return;
            foreach (SensorItem item in list)
            {
                try
                {
                    string field = SensorMapping.FieldFor(item);
                    if (field == null || _fieldByGuid.ContainsKey(item.Guid)) continue;
                    if (mgr.AddMonitoringItem(item))
                    {
                        _watching[item.Guid] = item;
                        _fieldByGuid[item.Guid] = field;
                    }
                }
                catch { }
            }
        }

        private void OnSensorUpdated(SensorItem item, double value)
        {
            if (_disposed || item == null) return;
            string field;
            if (!_fieldByGuid.TryGetValue(item.Guid, out field)) return;
            try
            {
                double scaled = SensorMapping.Scale(field, item, value);
                if (double.IsNaN(scaled) || double.IsInfinity(scaled)) return;
                _latest[field] = scaled;
                _bridge.UpdateSensor(field, scaled);
            }
            catch { }
        }
    }

    /// <summary>Name/unit based HWiNFO mapping into the core SensorReading fields.</summary>
    public static class SensorMapping
    {
        public static string FieldFor(SensorItem item)
        {
            if (item == null) return null;
            string src = (item.Source ?? "").ToLowerInvariant();
            string name = (item.Name ?? "").ToLowerInvariant();
            string unit = (item.Unit ?? "").ToLowerInvariant();
            bool hwinfo = src.Contains("hwinfo") || src.Contains("wigidash") || src.Contains("sensor");
            // Accept HWiNFO/Manager sensor hubs by name even if the Source label
            // differs between Manager versions; unrelated sensors won't match
            // these patterns anyway.
            if (!hwinfo && !name.Contains("cpu") && !name.Contains("gpu") && !name.Contains("memory") && !name.Contains("network"))
                return null;

            bool isTemp = unit.Contains("°c") || unit == "c" || name.Contains("temperature") || name.Contains("temp");
            bool isPct = unit.Contains("%");
            bool isClock = unit.Contains("mhz") || unit.Contains("ghz") || name.Contains("clock");

            if (name.Contains("gpu"))
            {
                if (name.Contains("memory") && (name.Contains("used"))) return "gpu_mem_used_mb";
                if (name.Contains("memory") && (name.Contains("total"))) return "gpu_mem_total_mb";
                if (name.Contains("vram") && name.Contains("used")) return "gpu_mem_used_mb";
                if (name.Contains("vram") && name.Contains("total")) return "gpu_mem_total_mb";
                if (isTemp) return "gpu_temp_c";
                if (name.Contains("usage") || name.Contains("load") || name.Contains("utilization")) return "gpu_load_pct";
                if (isClock) return "gpu_clock_mhz";
                return null;
            }
            if (name.Contains("physical memory") || name.Contains("ram") || (name.Contains("memory") && !name.Contains("vram")))
            {
                if (name.Contains("load") || isPct) return "ram_percent";
                if (name.Contains("available") || name.Contains("free")) return "ram_available_gb";
                if (name.Contains("total")) return "ram_total_gb";
                if (name.Contains("used")) return "ram_used_gb";
                return null;
            }
            if (name.Contains("network") || name.Contains("ethernet") || name.Contains("wi-fi") || name.Contains("wifi"))
            {
                bool down = name.Contains("down") || name.Contains("dl") || name.Contains("receive") || name.Contains("rx") || name.Contains("download");
                bool up = name.Contains("up") || name.Contains("ul") || name.Contains("send") || name.Contains("tx") || name.Contains("upload");
                if (down) return "net_rx_bps";
                if (up) return "net_tx_bps";
                return null;
            }
            if (name.Contains("cpu"))
            {
                if (name.Contains("tctl") || name.Contains("tdie") || name.Contains("package") || name.Contains("die") || isTemp)
                {
                    if (isTemp) return "cpu_temp_c";
                }
                if (name.Contains("total") && (name.Contains("usage") || name.Contains("load"))) return "cpu_load_pct";
                if (name.Contains("usage") || (isPct && name.Contains("load"))) return "cpu_load_pct";
                if (name.Contains("core clock") || name.Contains("core clocks") || name.Contains("cpu clock")) return "cpu_clock_mhz";
                if (isClock && !name.Contains("bus") && !name.Contains("memory")) return "cpu_clock_mhz";
                return null;
            }
            return null;
        }

        public static double Scale(string field, SensorItem item, double value)
        {
            string unit = (item.Unit ?? "").ToLowerInvariant();
            if (field == "cpu_clock_mhz" || field == "gpu_clock_mhz")
                return unit.Contains("ghz") ? value * 1000.0 : value;
            if (field == "ram_used_gb" || field == "ram_available_gb" || field == "ram_total_gb")
            {
                if (unit.Contains("mb")) return value / 1024.0;
                if (unit.Contains("kb")) return value / (1024.0 * 1024.0);
                if (unit.Contains("tb")) return value * 1024.0;
                if (unit.Contains("byte") || unit == "b") return value / (1024.0 * 1024.0 * 1024.0);
                return value; // already GB or %-sized fields
            }
            if (field == "gpu_mem_used_mb" || field == "gpu_mem_total_mb")
            {
                if (unit.Contains("gb")) return value * 1024.0;
                if (unit.Contains("kb")) return value / 1024.0;
                return value;
            }
            if (field == "net_rx_bps" || field == "net_tx_bps")
            {
                if (unit.Contains("gbps") || unit.Contains("gbit")) return value * 1e9 / 8.0;
                if (unit.Contains("mbps") || unit.Contains("mbit")) return value * 1e6 / 8.0;
                if (unit.Contains("kbps") || unit.Contains("kbit")) return value * 1e3 / 8.0;
                if (unit.Contains("kb/s") || unit.Contains("kib/s")) return value * 1024.0;
                if (unit.Contains("mb/s") || unit.Contains("mib/s")) return value * 1024.0 * 1024.0;
                if (unit.Contains("gb/s")) return value * 1024.0 * 1024.0 * 1024.0;
                return value;
            }
            return value;
        }
    }

    internal static class BridgeEnvironment
    {
        public static string ConfigDir
        {
            get
            {
                string env = Environment.GetEnvironmentVariable("WIGIMOD_CONFIG_DIR");
                if (!string.IsNullOrEmpty(env)) return env;
                return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "WigiMod");
            }
        }

        public static string ConfigPath => Path.Combine(ConfigDir, "dashboard.json");

        public static string FindEngineDir(string baseDir)
        {
            string env = Environment.GetEnvironmentVariable("WIGIMOD_ENGINE_DIR");
            if (!string.IsNullOrEmpty(env) && Directory.Exists(env)) return env;
            var candidates = new List<string>();
            if (!string.IsNullOrEmpty(baseDir))
            {
                candidates.Add(Path.Combine(baseDir, "engine"));
                candidates.Add(baseDir);
            }
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if (!string.IsNullOrEmpty(local))
            {
                candidates.Add(Path.Combine(local, "WigiMod", "engine"));
                candidates.Add(Path.Combine(local, "WigiMod"));
            }
            foreach (string c in candidates)
            {
                if (string.IsNullOrEmpty(c)) continue;
                if (Directory.Exists(Path.Combine(c, "wigimod")) ||
                    File.Exists(Path.Combine(c, "python.exe")) ||
                    File.Exists(Path.Combine(c, "python", "python.exe")))
                    return c;
            }
            return baseDir ?? "";
        }

        public static string EnsureConfig(string baseDir, string engineDir)
        {
            string dir = ConfigDir;
            Directory.CreateDirectory(dir);
            string path = ConfigPath;
            if (File.Exists(path)) return path;
            var sources = new List<string>();
            if (!string.IsNullOrEmpty(baseDir)) sources.Add(Path.Combine(baseDir, "default-dashboard.json"));
            if (!string.IsNullOrEmpty(engineDir))
            {
                sources.Add(Path.Combine(engineDir, "config", "dashboard.json"));
                sources.Add(Path.Combine(engineDir, "default-dashboard.json"));
            }
            if (!string.IsNullOrEmpty(baseDir))
            {
                sources.Add(Path.Combine(baseDir, "config", "dashboard.json"));
                sources.Add(Path.Combine(Path.GetDirectoryName(baseDir) ?? "", "default-dashboard.json"));
            }
            foreach (string src in sources)
            {
                try
                {
                    if (!string.IsNullOrEmpty(src) && File.Exists(src))
                    {
                        File.Copy(src, path, false);
                        return path;
                    }
                }
                catch { }
            }
            return path;
        }

        public static string FindPython(string engineDir, out string extraPrefix)
        {
            extraPrefix = "";
            var names = new List<string>();
            if (!string.IsNullOrEmpty(engineDir))
            {
                names.Add(Path.Combine(engineDir, "python.exe"));
                names.Add(Path.Combine(engineDir, "python", "python.exe"));
                names.Add(Path.Combine(engineDir, "runtime", "python.exe"));
            }
            foreach (string n in names)
            {
                if (File.Exists(n)) return n;
            }
            string env = Environment.GetEnvironmentVariable("WIGIMOD_PYTHON");
            if (!string.IsNullOrEmpty(env) && File.Exists(env)) return env;
            string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
            foreach (string part in pathEnv.Split(';'))
            {
                if (string.IsNullOrWhiteSpace(part)) continue;
                try
                {
                    string py = Path.Combine(part.Trim(), "py.exe");
                    if (File.Exists(py)) { extraPrefix = "-3 "; return py; }
                    string python = Path.Combine(part.Trim(), "python.exe");
                    if (File.Exists(python)) return python;
                }
                catch { }
            }
            return "python.exe";
        }

        public static string Quote(string arg)
        {
            if (arg == null) return "\"\"";
            return "\"" + arg.Replace("\"", "\\\"") + "\"";
        }
    }

    /// <summary>
    /// Hosts the Python bridge process, reads BGRA frame packets on stdout and
    /// writes newline-delimited JSON events/sensors on stdin.  A reader
    /// supervisor restarts the engine if it exits unexpectedly; a separate
    /// stderr reader drains logs and control lines so the pipe can never fill.
    /// </summary>
    public sealed class BridgeClient : IDisposable
    {
        private readonly int _width, _height;
        private readonly string _baseDir;
        private readonly BlockingCollection<string> _events = new BlockingCollection<string>(2048);
        private readonly ConcurrentDictionary<string, double> _sensors = new ConcurrentDictionary<string, double>();
        private readonly object _procLock = new object();
        private readonly object _logLock = new object();
        private readonly Queue<string> _recentLogs = new Queue<string>();
        private Process _process;
        private Thread _writer, _reader;
        private volatile bool _disposed;
        private volatile string _lastError = "";
        private string _configPath = "";
        private string _engineDir = "";
        private string _pythonPath = "";

        public event Action<Bitmap> FrameReady;
        public event Action<string> Log;

        public string LastError { get { return _lastError; } }
        public string ConfigPath { get { return _configPath; } }
        public string EngineDir { get { return _engineDir; } }
        public string PythonPath { get { return _pythonPath; } }
        public int FrameCount { get; private set; }
        public int RestartCount { get; private set; }

        public BridgeClient(IWidgetManager manager, string baseDir, int width, int height)
        {
            _baseDir = baseDir ?? AppDomain.CurrentDomain.BaseDirectory ?? "";
            _width = width;
            _height = height;
        }

        public void Start()
        {
            if (_reader != null || _disposed) return;
            _engineDir = BridgeEnvironment.FindEngineDir(_baseDir);
            _configPath = BridgeEnvironment.EnsureConfig(_baseDir, _engineDir);
            _reader = new Thread(ReaderSupervisor) { IsBackground = true, Name = "WigiModBridgeReader" };
            _writer = new Thread(WriterLoop) { IsBackground = true, Name = "WigiModBridgeWriter" };
            _writer.Start();
            _reader.Start();
        }

        private void EmitLog(string line)
        {
            if (string.IsNullOrEmpty(line)) return;
            lock (_logLock)
            {
                _recentLogs.Enqueue(line);
                while (_recentLogs.Count > 80) _recentLogs.Dequeue();
            }
            Action<string> handler = Log;
            if (handler != null)
            {
                try { handler(line); } catch { }
            }
        }

        public string RecentLogs()
        {
            lock (_logLock) return string.Join(Environment.NewLine, _recentLogs.ToArray());
        }

        private void Enqueue(string json)
        {
            if (_disposed) return;
            try { _events.TryAdd(json, 50); } catch { }
        }

        public void SendEvent(string type, int x, int y)
        {
            Enqueue(string.Format(CultureInfo.InvariantCulture,
                "{{\"type\":\"{0}\",\"x\":{1},\"y\":{2}}}", type, x, y));
        }

        public void SendControl(string json) => Enqueue(json);
        public void RequestFrame() => SendControl("{\"type\":\"request_frame\"}");
        public void UpdateSensor(string field, double value)
        {
            if (string.IsNullOrEmpty(field)) return;
            _sensors[field] = value;
        }

        private Process StartProcess()
        {
            string extraPrefix;
            string python = BridgeEnvironment.FindPython(_engineDir, out extraPrefix);
            List<string> pythonDirs = new List<string>();
            if (!string.IsNullOrEmpty(_engineDir))
            {
                pythonDirs.Add(_engineDir);
                pythonDirs.Add(Path.Combine(_engineDir, "Lib", "site-packages"));
                pythonDirs.Add(Path.Combine(_engineDir, "Lib"));
            }
            string existingPath = Environment.GetEnvironmentVariable("PYTHONPATH") ?? "";
            if (!string.IsNullOrEmpty(existingPath))
                pythonDirs.Add(existingPath);
            string args = extraPrefix + "-m wigimod.bridge";
            if (!string.IsNullOrEmpty(_configPath))
                args += " --config " + BridgeEnvironment.Quote(_configPath);
            args += string.Format(CultureInfo.InvariantCulture,
                " --width {0} --height {1} --mode windows", _width, _height);

            ProcessStartInfo psi = new ProcessStartInfo
            {
                FileName = python,
                Arguments = args,
                UseShellExecute = false,
                RedirectStandardInput = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                CreateNoWindow = true,
                WorkingDirectory = Directory.Exists(_engineDir) ? _engineDir : _baseDir,
            };
            try
            {
                if (pythonDirs.Count > 0)
                    psi.EnvironmentVariables["PYTHONPATH"] = string.Join(";", pythonDirs.Where(d => !string.IsNullOrEmpty(d)));
                psi.EnvironmentVariables["PYTHONUNBUFFERED"] = "1";
                psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            }
            catch { }
            _pythonPath = python;
            Process p = new Process { StartInfo = psi, EnableRaisingEvents = true };
            if (!p.Start())
                throw new InvalidOperationException("could not start " + python);
            try { p.StandardInput.AutoFlush = false; } catch { }
            try
            {
                Process captured = p;
                Thread errThread = new Thread(() => StderrLoop(captured)) { IsBackground = true, Name = "WigiModBridgeStderr" };
                errThread.Start();
            }
            catch { }
            _lastError = "";
            EmitLog("WigiMod engine started: " + python + " " + args);
            return p;
        }

        private Process EnsureProcess()
        {
            lock (_procLock)
            {
                if (_disposed) return null;
                if (_process != null)
                {
                    try
                    {
                        if (!_process.HasExited) return _process;
                    }
                    catch { }
                    InvalidateProcessLocked(_process);
                }
                try
                {
                    _process = StartProcess();
                    return _process;
                }
                catch (Exception ex)
                {
                    _lastError = "engine start failed: " + ex.Message;
                    EmitLog(_lastError);
                    return null;
                }
            }
        }

        private void InvalidateProcessLocked(Process p)
        {
            if (!ReferenceEquals(_process, p)) return;
            _process = null;
            try { if (!p.HasExited) p.Kill(); } catch { }
            try { p.Dispose(); } catch { }
        }

        private void InvalidateProcess(Process p)
        {
            lock (_procLock) InvalidateProcessLocked(p);
        }

        private void ReaderSupervisor()
        {
            while (!_disposed)
            {
                Process p = EnsureProcess();
                if (p == null)
                {
                    Thread.Sleep(600);
                    continue;
                }
                bool readAny = false;
                try
                {
                    Stream s = p.StandardOutput.BaseStream;
                    byte[] header = new byte[16];
                    byte[] bgra = new byte[_width * _height * 4];
                    while (!_disposed)
                    {
                        ReadExact(s, header, 16);
                        uint length = BitConverter.ToUInt32(header, 0);
                        uint w = BitConverter.ToUInt32(header, 4);
                        uint h = BitConverter.ToUInt32(header, 8);
                        uint seq = BitConverter.ToUInt32(header, 12);
                        if (w != (uint)_width || h != (uint)_height || length != (uint)bgra.Length)
                            throw new InvalidDataException(string.Format(CultureInfo.InvariantCulture,
                                "unexpected bridge frame {0}x{1} len={2}", w, h, length));
                        ReadExact(s, bgra, bgra.Length);
                        Bitmap bmp = new Bitmap(_width, _height, PixelFormat.Format32bppRgb);
                        try
                        {
                            BitmapData data = bmp.LockBits(new Rectangle(0, 0, _width, _height),
                                ImageLockMode.WriteOnly, PixelFormat.Format32bppRgb);
                            try
                            {
                                if (data.Stride == _width * 4)
                                    Marshal.Copy(bgra, 0, data.Scan0, bgra.Length);
                                else
                                    for (int y = 0; y < _height; y++)
                                        Marshal.Copy(bgra, y * _width * 4, IntPtr.Add(data.Scan0, y * data.Stride), _width * 4);
                            }
                            finally { bmp.UnlockBits(data); }
                            FrameCount++;
                            readAny = true;
                            Action<Bitmap> handler = FrameReady;
                            if (handler != null)
                            {
                                try { handler(bmp); } catch { }
                            }
                        }
                        finally { bmp.Dispose(); }
                    }
                }
                catch (Exception ex)
                {
                    if (!_disposed)
                    {
                        _lastError = "engine stream ended: " + ex.Message;
                        EmitLog(_lastError);
                    }
                }
                InvalidateProcess(p);
                if (_disposed) break;
                if (readAny || true)
                {
                    RestartCount++;
                    Thread.Sleep(500);
                }
            }
        }

        private void StderrLoop(Process p)
        {
            try
            {
                string line;
                while (!_disposed && (line = p.StandardError.ReadLine()) != null)
                {
                    if (line.StartsWith("WIGIMOD-CTL ", StringComparison.Ordinal))
                    {
                        // Control lines (media_control fallback/ready/error) are kept
                        // for diagnostics; native Windows media controls are handled
                        // inside the Python bridge via GSMTC.
                        if (line.Contains("\"error\"")) EmitLog(line);
                        continue;
                    }
                    EmitLog(line);
                }
            }
            catch { }
        }

        private void WriterLoop()
        {
            DateTime nextSensors = DateTime.UtcNow;
            while (!_disposed)
            {
                string ev;
                bool got = false;
                try { got = _events.TryTake(out ev, 10); }
                catch { got = false; ev = null; }
                if (got && ev != null)
                {
                    WriteLine(ev);
                }
                if (DateTime.UtcNow >= nextSensors)
                {
                    nextSensors = DateTime.UtcNow.AddMilliseconds(500);
                    if (!_sensors.IsEmpty)
                    {
                        StringBuilder sb = new StringBuilder(256);
                        sb.Append("{\"type\":\"sensors\",\"ts\":");
                        sb.Append(DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0);
                        sb.Append(",\"values\":{");
                        bool first = true;
                        foreach (KeyValuePair<string, double> kv in _sensors)
                        {
                            if (double.IsNaN(kv.Value) || double.IsInfinity(kv.Value)) continue;
                            if (!first) sb.Append(',');
                            first = false;
                            sb.Append('"').Append(kv.Key.Replace("\"", "")).Append("\":");
                            sb.Append(kv.Value.ToString("R", CultureInfo.InvariantCulture));
                        }
                        sb.Append("}}");
                        WriteLine(sb.ToString());
                    }
                }
            }
        }

        private void WriteLine(string line)
        {
            Process p;
            lock (_procLock) p = _process;
            if (p == null) return;
            try
            {
                if (p.HasExited) { InvalidateProcess(p); return; }
                p.StandardInput.WriteLine(line);
                p.StandardInput.Flush();
            }
            catch (Exception ex)
            {
                _lastError = "engine write failed: " + ex.Message;
                InvalidateProcess(p);
            }
        }

        private static void ReadExact(Stream s, byte[] buf, int count)
        {
            int off = 0;
            while (off < count)
            {
                int n = s.Read(buf, off, count - off);
                if (n <= 0) throw new EndOfStreamException("bridge pipe closed");
                off += n;
            }
        }

        public void Dispose()
        {
            if (_disposed) return;
            _disposed = true;
            try { _events.CompleteAdding(); } catch { }
            Process p;
            lock (_procLock)
            {
                p = _process;
                _process = null;
            }
            if (p != null)
            {
                try { if (!p.HasExited) p.Kill(); } catch { }
                try { p.Dispose(); } catch { }
            }
            try { if (_writer != null) _writer.Join(800); } catch { }
            try { if (_reader != null) _reader.Join(1200); } catch { }
        }
    }

    /// <summary>Small settings control shown by WigiDash Manager.</summary>
    public sealed class WigiModSettingsControl : UserControl
    {
        private readonly WigiModInstance _instance;
        private readonly BridgeClient _bridge;
        private readonly IWidgetManager _manager;
        private readonly TextBlock _status;

        public WigiModSettingsControl(WigiModInstance instance, BridgeClient bridge, IWidgetManager manager)
        {
            _instance = instance;
            _bridge = bridge;
            _manager = manager;

            var root = new StackPanel { Margin = new System.Windows.Thickness(12) };
            root.Children.Add(new TextBlock
            {
                Text = "WigiMod dashboard",
                FontWeight = System.Windows.FontWeights.SemiBold,
                Margin = new System.Windows.Thickness(0, 0, 0, 6),
            });
            root.Children.Add(new TextBlock
            {
                Text = "Config: " + _bridge.ConfigPath,
                TextWrapping = System.Windows.TextWrapping.Wrap,
            });
            root.Children.Add(new TextBlock
            {
                Text = "Engine: " + _bridge.EngineDir + "  (" + _bridge.PythonPath + ")",
                TextWrapping = System.Windows.TextWrapping.Wrap,
                Margin = new System.Windows.Thickness(0, 2, 0, 6),
            });
            var buttons = new WrapPanel { Margin = new System.Windows.Thickness(0, 4, 0, 6) };
            buttons.Children.Add(MakeButton("Open config folder", delegate
            {
                try
                {
                    string dir = Path.GetDirectoryName(_bridge.ConfigPath);
                    if (!string.IsNullOrEmpty(dir) && Directory.Exists(dir))
                        Process.Start(new ProcessStartInfo(dir) { UseShellExecute = true });
                }
                catch { }
            }));
            buttons.Children.Add(MakeButton("Edit dashboard.json", delegate
            {
                try
                {
                    if (File.Exists(_bridge.ConfigPath))
                        Process.Start(new ProcessStartInfo(_bridge.ConfigPath) { UseShellExecute = true });
                }
                catch { }
            }));
            buttons.Children.Add(MakeButton("Reload engine", delegate
            {
                _bridge.SendControl("{\"type\":\"reload\"}");
                if (_instance != null) _instance.RequestUpdate();
            }));
            root.Children.Add(buttons);
            _status = new TextBlock
            {
                TextWrapping = System.Windows.TextWrapping.Wrap,
                Margin = new System.Windows.Thickness(0, 4, 0, 0),
            };
            root.Children.Add(_status);
            root.Children.Add(new TextBlock
            {
                TextWrapping = System.Windows.TextWrapping.Wrap,
                Opacity = 0.75,
                Margin = new System.Windows.Thickness(0, 8, 0, 0),
                Text = "Place WigiMod at 5x4. HWiNFO sensors listed in the manager are mapped automatically " +
                       "to CPU, GPU, RAM and network tiles. Taps, swipes and long-press are forwarded to the " +
                       "dashboard; themes/weather/feeds are edited in dashboard.json or the control panel.\n\n" +
                       "Native media controls use Windows GSMTC. Fallback control lines are logged here.",
            });
            Content = root;
            Loaded += delegate { Refresh(); };
            UpdateStatus();
        }

        private static Button MakeButton(string text, System.Windows.RoutedEventHandler handler)
        {
            var b = new Button { Content = text, Padding = new System.Windows.Thickness(10, 3, 10, 3), Margin = new System.Windows.Thickness(0, 0, 6, 0) };
            b.Click += handler;
            return b;
        }

        private void Refresh()
        {
            UpdateStatus();
        }

        private void UpdateStatus()
        {
            try
            {
                string err = _bridge.LastError;
                if (!string.IsNullOrEmpty(err)) _status.Text = err;
                else _status.Text = "Engine running; frames rendered: " + _bridge.FrameCount;
            }
            catch { }
        }
    }
}
