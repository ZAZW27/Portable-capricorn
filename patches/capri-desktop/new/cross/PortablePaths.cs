using System;
using System.IO;
using Microsoft.Win32.SafeHandles;

namespace CapriDesktop
{
    internal static class PortablePaths
    {
        private static readonly string[] NonPosixFs =
        {
            "exfat", "vfat", "fat", "msdos", "ntfs", "ntfs3", "fuseblk", "cifs", "smb3"
        };

        internal static string DataFolder
        {
            get
            {
                string env = Environment.GetEnvironmentVariable("CAPRI_DATA_DIR");
                if (!string.IsNullOrWhiteSpace(env)) return Path.GetFullPath(env.Trim());
                string baseDir = AppContext.BaseDirectory;
                if (!string.IsNullOrEmpty(baseDir))
                {
                    string direct = Path.Combine(baseDir, "data");
                    if (Directory.Exists(direct) || File.Exists(Path.Combine(baseDir, "capri-portable.marker")))
                        return Path.GetFullPath(direct);
                    try
                    {
                        string shared = Path.GetFullPath(Path.Combine(baseDir, "..", "..", "data"));
                        if (Directory.Exists(shared)) return shared;
                    }
                    catch (Exception) { }
                }
                return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "Capri");
            }
        }

        internal static bool SupportsPosixModes(string path)
        {
            if (OperatingSystem.IsWindows()) return false;
            if (!OperatingSystem.IsLinux()) return true;
            try
            {
                string full = Path.GetFullPath(path).TrimEnd('/');
                if (full.Length == 0) full = "/";
                string bestFs = null;
                int bestLen = -1;
                foreach (string line in File.ReadLines("/proc/self/mountinfo"))
                {
                    int sep = line.IndexOf(" - ", StringComparison.Ordinal);
                    if (sep < 0) continue;
                    string[] left = line.Substring(0, sep).Split(' ');
                    if (left.Length < 5) continue;
                    string mount = UnescapeMount(left[4]).TrimEnd('/');
                    if (mount.Length == 0) mount = "/";
                    bool match = mount == "/" || full == mount || full.StartsWith(mount + "/", StringComparison.Ordinal);
                    if (!match || mount.Length <= bestLen) continue;
                    string[] right = line.Substring(sep + 3).Split(' ');
                    if (right.Length < 1) continue;
                    bestLen = mount.Length;
                    bestFs = right[0];
                }
                if (string.IsNullOrEmpty(bestFs)) return true;
                for (int i = 0; i < NonPosixFs.Length; i++)
                    if (string.Equals(bestFs, NonPosixFs[i], StringComparison.OrdinalIgnoreCase)) return false;
                return true;
            }
            catch (Exception) { return true; }
        }

        private static string UnescapeMount(string raw)
        {
            if (string.IsNullOrEmpty(raw) || raw.IndexOf('\\') < 0) return raw;
            return raw.Replace("\\040", " ").Replace("\\011", "\t").Replace("\\012", "\n").Replace("\\134", "\\");
        }

        internal static void CreatePrivateDirectory(string path)
        {
            if (OperatingSystem.IsWindows() || !SupportsPosixModes(path))
            {
                Directory.CreateDirectory(path);
                return;
            }
            Directory.CreateDirectory(path, UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute);
        }

        internal static FileStreamOptions PrivateWriteOptions(string path, FileMode mode = FileMode.Create, FileShare share = FileShare.Read)
        {
            FileStreamOptions options = new FileStreamOptions { Mode = mode, Access = FileAccess.Write, Share = share };
            if (!OperatingSystem.IsWindows() && SupportsPosixModes(path))
                options.UnixCreateMode = UnixFileMode.UserRead | UnixFileMode.UserWrite;
            return options;
        }

        internal static void EnsurePrivateFile(SafeFileHandle handle, string path)
        {
            if (OperatingSystem.IsWindows() || !SupportsPosixModes(path)) return;
            File.SetUnixFileMode(handle, UnixFileMode.UserRead | UnixFileMode.UserWrite);
        }

        internal static void EnsurePrivateFile(string path)
        {
            if (OperatingSystem.IsWindows() || !SupportsPosixModes(path)) return;
            File.SetUnixFileMode(path, UnixFileMode.UserRead | UnixFileMode.UserWrite);
        }

        internal static bool IsPrivateMode(string path, UnixFileMode allowed)
        {
            if (OperatingSystem.IsWindows() || !SupportsPosixModes(path)) return true;
            return (File.GetUnixFileMode(path) & ~allowed) == 0;
        }

        internal static bool IsPrivateMode(SafeFileHandle handle, string path, UnixFileMode allowed)
        {
            if (OperatingSystem.IsWindows() || !SupportsPosixModes(path)) return true;
            return (File.GetUnixFileMode(handle) & ~allowed) == 0;
        }
    }
}
