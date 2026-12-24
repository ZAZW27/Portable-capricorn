using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

namespace CapriDesktop
{
    internal sealed class OmniVoiceEntry
    {
        internal string Name;
        internal bool Cached;
    }

    // Direct local OmniVoice TTS worker over stdin/stdout JSON.
    // Starts lazily when voice is enabled and exits immediately on Shutdown() / Dispose()
    // so zero GPU/RAM is used when voice is turned off.
    internal sealed class OmniVoiceSpeaker : ISpeaker, IDisposable
    {
        private static readonly string[] AudioExts = { ".wav", ".mp3", ".flac", ".ogg", ".m4a" };
        private readonly SemaphoreSlim gate = new SemaphoreSlim(1, 1);
        private readonly object procLock = new object();
        private Process proc;
        private StreamWriter stdin;
        private StreamReader stdout;
        private CancellationTokenSource activeCancel;
        private int nextId;
        private bool warm;
        private bool disposed;

        internal volatile string VoiceName;
        internal volatile string Engine = Speakers.OmniVoice;

        internal string EngineDisplayName
        {
            get
            {
                string e = Engine;
                return e == Speakers.CosyVoice ? "CosyVoice 3" : e == Speakers.GptSoVits ? "GPT-SoVITS" : "OmniVoice";
            }
        }

        internal void SetEngine(string engine)
        {
            string norm = engine == Speakers.CosyVoice || engine == Speakers.GptSoVits ? engine : Speakers.OmniVoice;
            if (Engine == norm) return;
            Shutdown();
            Engine = norm;
        }

        public string Name { get { return EngineDisplayName + " (local)"; } }

        internal string VoicesFolder
        {
            get { return Path.Combine(PortablePaths.DataFolder, "voices"); }
        }

        internal string WorkerPath
        {
            get
            {
                string e = Engine;
                string folderName = e == Speakers.CosyVoice ? "cosyvoice" : e == Speakers.GptSoVits ? "gptsovits" : "omnivoice";
                string envKey = e == Speakers.CosyVoice ? "CAPRI_COSYVOICE_WORKER" : e == Speakers.GptSoVits ? "CAPRI_GPTSOVITS_WORKER" : "CAPRI_OMNIVOICE_WORKER";
                string env = Environment.GetEnvironmentVariable(envKey);
                if (!string.IsNullOrWhiteSpace(env) && File.Exists(env.Trim())) return env.Trim();

                try
                {
                    string fromData = Path.GetFullPath(Path.Combine(PortablePaths.DataFolder, "..", folderName, "worker.py"));
                    if (File.Exists(fromData)) return fromData;
                }
                catch (Exception) { }

                try
                {
                    string fromBase = Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, "..", "..", folderName, "worker.py"));
                    if (File.Exists(fromBase)) return fromBase;
                }
                catch (Exception) { }

                return null;
            }
        }

        internal string PythonPath
        {
            get
            {
                string e = Engine;
                bool useCapriEnv = e == Speakers.CosyVoice || e == Speakers.GptSoVits;
                string envKey = useCapriEnv ? "CAPRI_TTS_PYTHON" : "CAPRI_OMNIVOICE_PYTHON";
                string env = Environment.GetEnvironmentVariable(envKey);
                if (!string.IsNullOrWhiteSpace(env) && File.Exists(env.Trim())) return env.Trim();

                string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
                if (OperatingSystem.IsWindows())
                {
                    string[] winCandidates = useCapriEnv
                        ? new[]
                        {
                            Path.Combine(home, "miniconda3", "envs", "capri", "python.exe"),
                            Path.Combine(home, "miniconda", "envs", "capri", "python.exe"),
                            Path.Combine(home, "anaconda3", "envs", "capri", "python.exe"),
                            Path.Combine(home, "miniconda3", "python.exe"),
                        }
                        : new[]
                        {
                            Path.Combine(home, "miniconda3", "python.exe"),
                            Path.Combine(home, "miniconda", "python.exe"),
                            Path.Combine(home, "anaconda3", "python.exe"),
                        };
                    foreach (string c in winCandidates) if (File.Exists(c)) return c;
                    return FindOnPath("python.exe") ?? FindOnPath("python3.exe");
                }
                else
                {
                    string[] unixCandidates = useCapriEnv
                        ? new[]
                        {
                            Path.Combine(home, "miniconda", "envs", "capri", "bin", "python"),
                            Path.Combine(home, "miniconda3", "envs", "capri", "bin", "python"),
                            Path.Combine(home, "anaconda3", "envs", "capri", "bin", "python"),
                            Path.Combine(home, "miniconda", "bin", "python3"),
                            "/usr/bin/python3",
                        }
                        : new[]
                        {
                            Path.Combine(home, "miniconda", "bin", "python3"),
                            Path.Combine(home, "miniconda3", "bin", "python3"),
                            Path.Combine(home, "anaconda3", "bin", "python3"),
                            "/usr/bin/python3",
                        };
                    foreach (string c in unixCandidates) if (File.Exists(c)) return c;
                    return FindOnPath("python3") ?? FindOnPath("python");
                }
            }
        }

        public bool Ready
        {
            get { return !string.IsNullOrEmpty(WorkerPath) && !string.IsNullOrEmpty(PythonPath); }
        }

        internal bool Running
        {
            get
            {
                lock (procLock)
                {
                    try { return proc != null && !proc.HasExited; }
                    catch (Exception) { return false; }
                }
            }
        }

        internal string ActiveVoiceLabel
        {
            get
            {
                string v = (VoiceName ?? "").Trim();
                return v.Length == 0 || string.Equals(v, "default", StringComparison.OrdinalIgnoreCase)
                    ? "Default (Voice Design)"
                    : v;
            }
        }

        internal List<OmniVoiceEntry> ListVoices()
        {
            var map = new Dictionary<string, bool>(StringComparer.OrdinalIgnoreCase);
            try
            {
                string dir = VoicesFolder;
                if (Directory.Exists(dir))
                {
                    foreach (string file in Directory.GetFiles(dir))
                    {
                        string ext = Path.GetExtension(file);
                        string stem = Path.GetFileNameWithoutExtension(file);
                        if (string.IsNullOrWhiteSpace(stem) || stem.StartsWith(".", StringComparison.Ordinal)) continue;
                        if (string.Equals(ext, ".pt", StringComparison.OrdinalIgnoreCase))
                        {
                            map[stem] = true;
                        }
                        else if (Array.IndexOf(AudioExts, ext.ToLowerInvariant()) >= 0)
                        {
                            if (!map.ContainsKey(stem)) map[stem] = false;
                        }
                    }
                }
            }
            catch (Exception) { }

            var list = new List<OmniVoiceEntry>(map.Count);
            foreach (var kv in map) list.Add(new OmniVoiceEntry { Name = kv.Key, Cached = kv.Value });
            list.Sort((a, b) => string.Compare(a.Name, b.Name, StringComparison.OrdinalIgnoreCase));
            return list;
        }

        public byte[] Speak(string text)
        {
            string spoken = Voice.Spoken(text);
            if (spoken.Length == 0) return null;

            string voice = (VoiceName ?? "").Trim();
            if (voice.Length == 0) voice = "default";

            var req = new Dictionary<string, object>
            {
                ["op"] = "synthesize",
                ["text"] = spoken,
                ["voice"] = voice,
                ["num_step"] = 32,
            };

            int timeoutMs = warm ? 60000 : 180000;
            using (JsonDocument doc = SendRequest(req, timeoutMs))
            {
                JsonElement root = doc.RootElement;
                if (!root.TryGetProperty("ok", out JsonElement okEl) || !okEl.GetBoolean())
                {
                    string err = root.TryGetProperty("error", out JsonElement errEl) ? errEl.GetString() : "OmniVoice failed.";
                    throw new VoiceException(err ?? "OmniVoice failed.");
                }
                warm = true;
                string b64 = root.GetProperty("wav_b64").GetString();
                if (string.IsNullOrEmpty(b64)) throw new VoiceException("OmniVoice returned empty audio.");
                return Convert.FromBase64String(b64);
            }
        }

        internal void SpeakStream(string text, Action<byte[]> onChunk)
        {
            string spoken = Voice.Spoken(text);
            if (spoken.Length == 0) return;

            string voice = (VoiceName ?? "").Trim();
            if (voice.Length == 0) voice = "default";

            var payload = new Dictionary<string, object>
            {
                ["op"] = "synthesize_stream",
                ["text"] = spoken,
                ["voice"] = voice,
            };

            gate.Wait();
            CancellationTokenSource cts = null;
            try
            {
                EnsureStarted();
                int id = Interlocked.Increment(ref nextId);
                payload["id"] = id;
                string line = JsonSerializer.Serialize(payload);

                StreamWriter w;
                StreamReader r;
                lock (procLock)
                {
                    w = stdin;
                    r = stdout;
                    cts = new CancellationTokenSource(warm ? 60000 : 180000);
                    activeCancel = cts;
                }
                if (w == null || r == null) throw new VoiceException(EngineDisplayName + " worker is not running.");

                w.WriteLine(line);
                w.Flush();

                while (true)
                {
                    string reply = r.ReadLineAsync(cts.Token).AsTask().GetAwaiter().GetResult();
                    if (reply == null)
                    {
                        Shutdown();
                        throw new VoiceException(EngineDisplayName + " worker exited unexpectedly.");
                    }
                    using (JsonDocument doc = JsonDocument.Parse(reply))
                    {
                        JsonElement root = doc.RootElement;
                        if (!root.TryGetProperty("ok", out JsonElement okEl) || !okEl.GetBoolean())
                        {
                            string err = root.TryGetProperty("error", out JsonElement errEl) ? errEl.GetString() : (EngineDisplayName + " failed.");
                            throw new VoiceException(err ?? "TTS failed.");
                        }
                        warm = true;
                        if (root.TryGetProperty("done", out JsonElement doneEl) && doneEl.GetBoolean()) break;
                        if (root.TryGetProperty("wav_b64", out JsonElement b64El))
                        {
                            string b64 = b64El.GetString();
                            if (!string.IsNullOrEmpty(b64)) onChunk(Convert.FromBase64String(b64));
                        }
                    }
                }
            }
            catch (OperationCanceledException)
            {
                throw new VoiceException(EngineDisplayName + " timed out or was cancelled.");
            }
            catch (VoiceException) { throw; }
            catch (Exception error)
            {
                Shutdown();
                throw new VoiceException(EngineDisplayName + " error: " + error.Message);
            }
            finally
            {
                lock (procLock) { if (ReferenceEquals(activeCancel, cts)) activeCancel = null; }
                try { cts?.Dispose(); } catch (Exception) { }
                gate.Release();
            }
        }

        internal string CreateSnapshot(string audioPath, string name = null, string refText = null)
        {
            if (string.IsNullOrWhiteSpace(audioPath) || !File.Exists(audioPath))
                throw new VoiceException("Audio file not found: " + audioPath);

            var req = new Dictionary<string, object>
            {
                ["op"] = "snapshot",
                ["audio"] = audioPath,
                ["name"] = (name ?? "").Trim(),
                ["ref_text"] = (refText ?? "").Trim(),
            };

            using (JsonDocument doc = SendRequest(req, 180000))
            {
                JsonElement root = doc.RootElement;
                if (!root.TryGetProperty("ok", out JsonElement okEl) || !okEl.GetBoolean())
                {
                    string err = root.TryGetProperty("error", out JsonElement errEl) ? errEl.GetString() : "Snapshot creation failed.";
                    throw new VoiceException(err ?? "Snapshot creation failed.");
                }
                warm = true;
                return root.TryGetProperty("voice", out JsonElement vEl) ? (vEl.GetString() ?? "voice") : "voice";
            }
        }

        internal void Cancel()
        {
            lock (procLock)
            {
                try { activeCancel?.Cancel(); } catch (Exception) { }
            }
        }

        internal void Shutdown()
        {
            Cancel();
            Process p;
            StreamWriter w;
            lock (procLock)
            {
                p = proc;
                w = stdin;
                proc = null;
                stdin = null;
                stdout = null;
                warm = false;
            }
            if (p == null) return;
            try
            {
                if (w != null)
                {
                    try { w.WriteLine("{\"id\":0,\"op\":\"shutdown\"}"); w.Flush(); } catch (Exception) { }
                    try { w.Close(); } catch (Exception) { }
                }
                if (!p.HasExited && !p.WaitForExit(1500))
                {
                    try { p.Kill(true); } catch (Exception) { }
                }
            }
            catch (Exception) { }
            finally
            {
                try { p.Dispose(); } catch (Exception) { }
            }
        }

        public void Dispose()
        {
            disposed = true;
            Shutdown();
            try { gate.Dispose(); } catch (Exception) { }
        }

        private void EnsureStarted()
        {
            lock (procLock)
            {
                if (disposed) throw new VoiceException("OmniVoice is shutting down.");
                if (proc != null && !proc.HasExited) return;
                try { proc?.Dispose(); } catch (Exception) { }
                proc = null;
                stdin = null;
                stdout = null;
                warm = false;

                string py = PythonPath;
                string worker = WorkerPath;
                if (string.IsNullOrEmpty(py)) throw new VoiceException("Python runtime not found for OmniVoice.");
                if (string.IsNullOrEmpty(worker)) throw new VoiceException("OmniVoice worker.py not found in Assistant/omnivoice.");

                Directory.CreateDirectory(VoicesFolder);

                var utf8NoBom = new UTF8Encoding(false);
                var psi = new ProcessStartInfo
                {
                    FileName = py,
                    UseShellExecute = false,
                    RedirectStandardInput = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    CreateNoWindow = true,
                    StandardInputEncoding = utf8NoBom,
                    StandardOutputEncoding = utf8NoBom,
                    StandardErrorEncoding = utf8NoBom,
                    WorkingDirectory = Path.GetDirectoryName(worker) ?? PortablePaths.DataFolder,
                };
                psi.ArgumentList.Add("-u");
                psi.ArgumentList.Add(worker);
                psi.ArgumentList.Add(VoicesFolder);
                psi.Environment["PYTHONUNBUFFERED"] = "1";
                psi.Environment["PYTHONPATH"] = Path.GetDirectoryName(worker) ?? "";

                var started = Process.Start(psi);
                if (started == null) throw new VoiceException("Could not start OmniVoice worker.");
                started.ErrorDataReceived += (_, e) =>
                {
                    if (!string.IsNullOrWhiteSpace(e.Data)) Brain.Log(EngineDisplayName, -1, e.Data);
                };
                started.BeginErrorReadLine();

                proc = started;
                stdin = started.StandardInput;
                stdout = started.StandardOutput;
            }
        }

        private JsonDocument SendRequest(Dictionary<string, object> payload, int timeoutMs)
        {
            gate.Wait();
            CancellationTokenSource cts = null;
            try
            {
                EnsureStarted();
                int id = Interlocked.Increment(ref nextId);
                payload["id"] = id;
                string line = JsonSerializer.Serialize(payload);

                StreamWriter w;
                StreamReader r;
                lock (procLock)
                {
                    w = stdin;
                    r = stdout;
                    cts = new CancellationTokenSource(timeoutMs);
                    activeCancel = cts;
                }

                if (w == null || r == null) throw new VoiceException("OmniVoice worker is not running.");

                w.WriteLine(line);
                w.Flush();

                Task<string> readTask = r.ReadLineAsync(cts.Token).AsTask();
                string reply = readTask.GetAwaiter().GetResult();
                if (reply == null)
                {
                    Shutdown();
                    throw new VoiceException("OmniVoice worker exited unexpectedly. Check data/errors.txt for details.");
                }
                return JsonDocument.Parse(reply);
            }
            catch (OperationCanceledException)
            {
                throw new VoiceException("OmniVoice timed out or was cancelled.");
            }
            catch (VoiceException)
            {
                throw;
            }
            catch (Exception error)
            {
                Shutdown();
                throw new VoiceException("OmniVoice error: " + error.Message);
            }
            finally
            {
                lock (procLock)
                {
                    if (ReferenceEquals(activeCancel, cts)) activeCancel = null;
                }
                try { cts?.Dispose(); } catch (Exception) { }
                gate.Release();
            }
        }

        private static string FindOnPath(string exe)
        {
            string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
            foreach (string dir in pathEnv.Split(Path.PathSeparator))
            {
                if (string.IsNullOrWhiteSpace(dir)) continue;
                try
                {
                    string candidate = Path.Combine(dir.Trim(), exe);
                    if (File.Exists(candidate)) return candidate;
                }
                catch (Exception) { }
            }
            return null;
        }
    }
}
