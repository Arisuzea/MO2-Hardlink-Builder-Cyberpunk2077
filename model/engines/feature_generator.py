"""Generate launch instructions, Steam settings, and the standalone launcher."""
import logging
import os
import subprocess
from pathlib import Path

from ..config import DEFAULT_MAX_SAVES

logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("hardlink_audit")

# csc.exe search order — Framework64 preferred, 32-bit fallback, v4 before v3.5
_CSC_SEARCH_PATHS = [
    r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe",
    r"C:\Windows\Microsoft.NET\Framework64\v3.5\csc.exe",
    r"C:\Windows\Microsoft.NET\Framework64\v2.0.50727\csc.exe",
    r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe",
    r"C:\Windows\Microsoft.NET\Framework\v3.5\csc.exe",
    r"C:\Windows\Microsoft.NET\Framework\v2.0.50727\csc.exe",
]

# Replace named placeholders while preserving C# braces.
_CS_TEMPLATE = r"""using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Threading;

[assembly: AssemblyProduct("MO2 Hardlink Builder Session Launcher")]

class StandaloneLauncher
{
    static readonly string BaseDir = AppDomain.CurrentDomain.BaseDirectory;
    static readonly string LogFile = Path.Combine(BaseDir, "wrapper.log");
    const string StateName = "_wrapper_state.json";
    static readonly string StateFile = Path.Combine(BaseDir, StateName);
    static readonly int OwnPid = Process.GetCurrentProcess().Id;
    const string BakSuffix = ".bak_standalone";
    const string StagingName = "_standalone_saves_staging";
    const string RevisionStagingName = "_revision_staging";
    const int DefaultMaxSaves = {DEFAULT_MAX_SAVES};
    static readonly Dictionary<string, string[]> SaveCompanions =
        new Dictionary<string, string[]>(StringComparer.OrdinalIgnoreCase)
    {
        { ".ess", new[] { ".skse", ".obse" } },
        { ".fos", new[] { ".f4se", ".nvse" } },
        { ".sfs", new[] { ".sfse" } },
        { ".sav", new string[0] }
    };
    static readonly HashSet<string> CompanionExtensions = new HashSet<string>(
        new[] { ".skse", ".obse", ".f4se", ".nvse", ".sfse" }, StringComparer.OrdinalIgnoreCase);

    // Prefix added to every log line while recovery runs ("Recovery: ").
    static string Phase = "";

    static void Log(string msg)
    {
        try
        {
            string line = "[" + DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + "] [pid "
                + OwnPid + "] " + Phase + msg + "\n";
            byte[] bytes = new UTF8Encoding(false).GetBytes(line);
            using (FileStream fs = new FileStream(LogFile, FileMode.Append,
                       FileAccess.Write, FileShare.ReadWrite))
                fs.Write(bytes, 0, bytes.Length);
        }
        catch { }
    }

    // Test hooks are available only in builds compiled with MO2HB_TEST.
    static string GetDocumentsRoot()
    {
#if MO2HB_TEST
        string t = Environment.GetEnvironmentVariable("MO2HB_TEST_DOCS");
        if (!string.IsNullOrEmpty(t)) return t;
#endif
        return Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments);
    }

    static string GetLocalAppDataRoot()
    {
#if MO2HB_TEST
        string t = Environment.GetEnvironmentVariable("MO2HB_TEST_LOCALAPPDATA");
        if (!string.IsNullOrEmpty(t)) return t;
#endif
        return Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
    }

    // Minimal JSON helpers — no external assemblies required.
    // < and > are illegal in Windows paths so <<< / >>> are safe separators.
    static string JsonEscape(string s)
    {
        return s.Replace("\\", "\\\\").Replace("\"", "\\\"");
    }

    // Pair record: dest<<<backup<<<existed   (existed: 1 = original was present, 0 = absent).
    // Records written by older launchers have no third field and read back as "?".
    static string EncodePairs(List<string[]> pairs)
    {
        var parts = new List<string>();
        foreach (string[] pair in pairs)
        {
            string existed = pair.Length > 2 ? pair[2] : "?";
            parts.Add(JsonEscape(pair[0]) + "<<<" + JsonEscape(pair[1]) + "<<<" + existed);
        }
        return string.Join(">>>", parts.ToArray());
    }

    static List<string[]> ParsePairs(string encoded)
    {
        var result = new List<string[]>();
        if (string.IsNullOrEmpty(encoded)) return result;
        foreach (string rec in encoded.Split(new string[] { ">>>" },
                     StringSplitOptions.RemoveEmptyEntries))
        {
            string[] f = rec.Split(new string[] { "<<<" }, StringSplitOptions.None);
            if (f.Length < 2) continue;
            result.Add(new string[] { f[0], f[1], f.Length > 2 ? f[2] : "?" });
        }
        return result;
    }

    // Write recovery state to a temporary file and replace it atomically.
    static void WriteState(string stateFile, string state, string savesSource, string savesTarget,
                            string profileName, List<string[]> iniPairs,
                            List<string[]> appDataPairs, List<string> docsOnlySaves)
    {
        var dosParts = new List<string>();
        foreach (string s in docsOnlySaves)
            dosParts.Add(JsonEscape(s));

        string json =
            "{\n" +
            "  \"state\": \""            + JsonEscape(state)       + "\",\n" +
            "  \"saves_source\": \""     + JsonEscape(savesSource) + "\",\n" +
            "  \"saves_target\": \""     + JsonEscape(savesTarget) + "\",\n" +
            "  \"profile_name\": \""     + JsonEscape(profileName) + "\",\n" +
            "  \"timestamp\": \""        + DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + "\",\n" +
            "  \"ini_pairs\": \""        + EncodePairs(iniPairs)   + "\",\n" +
            "  \"appdata_pairs\": \""    + EncodePairs(appDataPairs) + "\",\n" +
            "  \"docs_only_saves\": \""  + string.Join(";", dosParts.ToArray()) + "\"\n" +
            "}";
        WriteAtomic(stateFile, json);
    }

    static bool RecoveryFileExists(string path)
    {
        try
        {
            if ((File.GetAttributes(path) & FileAttributes.Directory) != 0)
                throw new IOException("Expected a recovery file: " + path);
            return true;
        }
        catch (FileNotFoundException) { return false; }
        catch (DirectoryNotFoundException) { return false; }
    }

    static void WriteAtomic(string path, string text)
    {
        string temporary = path + ".tmp";
        byte[] bytes = new UTF8Encoding(false).GetBytes(text);
        using (var stream = new FileStream(temporary, FileMode.Create, FileAccess.Write, FileShare.None))
        {
            stream.Write(bytes, 0, bytes.Length);
            stream.Flush(true);
        }
        if (RecoveryFileExists(path)) File.Replace(temporary, path, null);
        else File.Move(temporary, path);
    }

    static Dictionary<string, string> ReadState(string path)
    {
        var result = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        foreach (string line in File.ReadAllLines(path))
        {
            int keyQ1 = line.IndexOf('"');
            if (keyQ1 < 0) continue;
            int keyQ2 = line.IndexOf('"', keyQ1 + 1);
            if (keyQ2 < 0) continue;
            string key = line.Substring(keyQ1 + 1, keyQ2 - keyQ1 - 1);

            int colon = line.IndexOf(':', keyQ2 + 1);
            if (colon < 0) continue;
            int valQ1 = line.IndexOf('"', colon + 1);
            int valQ2 = line.LastIndexOf('"');
            if (valQ1 < 0 || valQ2 <= valQ1) continue;
            string val = line.Substring(valQ1 + 1, valQ2 - valQ1 - 1);
            val = val.Replace("\\\\", "\x01").Replace("\\\"", "\"").Replace("\x01", "\\");
            result[key] = val;
        }
        return result;
    }

    static void SafeDelete(string path)
    {
        try { if (File.Exists(path)) File.Delete(path); }
        catch (Exception ex) { Log("WARNING: could not delete " + path + ": " + ex.Message); }
    }

    static bool RemoveStagingDirectory(string path)
    {
        FileAttributes attributes;
        try { attributes = File.GetAttributes(path); }
        catch (FileNotFoundException) { return true; }
        catch (DirectoryNotFoundException) { return true; }
        catch (Exception ex)
        {
            Log("WARNING: could not inspect staging directory " + path + ": " + ex.Message);
            return false;
        }

        if ((attributes & FileAttributes.Directory) == 0 || (attributes & FileAttributes.ReparsePoint) != 0)
        {
            Log("WARNING: unexpected item at staging path " + path);
            return false;
        }
        try { Directory.Delete(path, true); return true; }
        catch (Exception ex)
        {
            Log("WARNING: could not remove staging directory " + path + ": " + ex.Message);
            return false;
        }
    }

    // Use the first existing directory name, or the preferred name for a new directory.
    static string FindDirectory(string parent, string[] candidates)
    {
        foreach (string name in candidates)
        {
            string full = Path.Combine(parent, name);
            if (Directory.Exists(full)) return full;
        }
        return Path.Combine(parent, candidates[0]);
    }

    // P/Invoke — no System.Windows.Forms reference required.
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int MessageBox(IntPtr hWnd, string text, string caption, uint type);

    // MB_OK (0x0) | MB_ICONERROR (0x10) = 0x10
    static void AbortWithError(string reason)
    {
        Log("LAUNCH ABORTED: " + reason);
#if !MO2HB_TEST
        MessageBox(IntPtr.Zero, reason, "Standalone Launcher — Launch Aborted", 0x00000010);
#endif
    }

    // MB_OK (0x0) | MB_ICONINFORMATION (0x40) = 0x40
    static void Notify(string text)
    {
        Log(text);
#if !MO2HB_TEST
        MessageBox(IntPtr.Zero, text, "Standalone Launcher", 0x00000040);
#endif
    }

    // Returns true when ownership was obtained. 'abandoned' is set when the previous owner
    // terminated without releasing (killed / crashed); ownership is still granted.
    static bool Acquire(Mutex m, int timeoutMs, out bool abandoned)
    {
        abandoned = false;
        try { return m.WaitOne(timeoutMs, false); }
        catch (AbandonedMutexException) { abandoned = true; return true; }
    }

    // Find the game under either its usual name or the name used by a direct wrapper.
    static List<Process> FindGameProcesses(string gameName)
    {
        var list = new List<Process>();
        if (string.IsNullOrEmpty(gameName)) return list;
        string self = null;
        try { self = Assembly.GetEntryAssembly().Location; } catch { }
        foreach (Process p in Process.GetProcessesByName(gameName))
        {
            if (p.Id == OwnPid) continue;
            try
            {
                string image = p.MainModule.FileName;
                if ((self != null && string.Equals(image, self, StringComparison.OrdinalIgnoreCase))
                    || FileVersionInfo.GetVersionInfo(image).ProductName
                        == "MO2 Hardlink Builder Session Launcher")
                    continue;
            }
            catch { }
            list.Add(p);
        }
        list.AddRange(Process.GetProcessesByName("_" + gameName + "_original"));
        return list;
    }

    // A game left running by a terminated wrapper (or started outside it) still uses the
    // injected INI/AppData files; they must not be restored underneath it.
    static void WaitForOrphanedGame(string gameName)
    {
        List<Process> ps = FindGameProcesses(gameName);
        if (ps.Count == 0) return;
        Log("Game process '" + gameName + "' is still running (left by a terminated wrapper or "
            + "started externally). Waiting for it to exit before recovery/injection...");
        foreach (Process p in ps)
        {
            try { p.WaitForExit(); } catch { }
        }
        Log("Game process exited.");
    }

    class SyncStats
    {
        public int Added, Updated, Unchanged, Identical, Stale, Revisions, Failed;
    }

    static string Md5Hex(string path)
    {
        using (FileStream fs = File.OpenRead(path))
        using (MD5 md5 = MD5.Create())
            return BitConverter.ToString(md5.ComputeHash(fs));
    }

    // Copies src to the staging path and verifies the copy by MD5. On any problem the staged
    // copy is removed and false is returned; the source is never touched here.
    static bool StageVerified(string src, string staged, string rel)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(staged));
        File.Copy(src, staged, true);
        string a, b;
        try
        {
            a = Md5Hex(src);
            b = Md5Hex(staged);
        }
        catch (Exception hashEx)
        {
            Log("WARNING: MD5 check failed for " + rel + ": " + hashEx.Message
                + " — source preserved.");
            SafeDelete(staged);
            return false;
        }
        if (a != b)
        {
            Log("WARNING: MD5 mismatch for staged save " + rel + " — source preserved.");
            SafeDelete(staged);
            return false;
        }
        return true;
    }

    // Deletes a Documents-side source file; true only if it is really gone.
    static bool RemoveSource(string sf)
    {
        try { File.Delete(sf); return true; }
        catch (DirectoryNotFoundException) { return true; }
        catch (Exception ex)
        {
            Log("WARNING: could not remove synced Documents save " + sf + ": " + ex.Message);
            return false;
        }
    }

    static string BackupRoot(string savesRoot)
    {
        return Path.Combine(Path.GetDirectoryName(savesRoot), "_sync_backup");
    }

    static bool HasLegacyRevision(string backupRoot, string relativePath, string digest)
    {
        // Older archives separated revisions by source and timestamp.
        foreach (string origin in new[] { "MO2", "Documents", "Documents-before-launch" })
        {
            string folder = Path.Combine(backupRoot, origin);
            if (!Directory.Exists(folder)) continue;
            foreach (string revision in Directory.EnumerateDirectories(folder, "*-" + digest))
            {
                string backup = Path.Combine(revision, relativePath);
                if (File.Exists(backup) && Md5Hex(backup) == digest) return true;
            }
        }
        return false;
    }

    static bool PreserveSaveRevision(string source, string savesRoot, string relativePath, string origin)
    {
        string digest = Md5Hex(source);
        string backupRoot = BackupRoot(savesRoot);
        string backup = Path.Combine(backupRoot, digest, relativePath);
        if (RecoveryFileExists(backup))
        {
            if (Md5Hex(backup) != digest)
                throw new IOException("Save revision has unexpected contents: " + backup);
            return false;
        }
        if (HasLegacyRevision(backupRoot, relativePath, digest)) return false;

        string temporary = Path.Combine(backupRoot, RevisionStagingName, digest + ".tmp");
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(backup));
            Directory.CreateDirectory(Path.GetDirectoryName(temporary));
            using (var input = File.OpenRead(source))
            using (var output = new FileStream(temporary, FileMode.Create, FileAccess.Write, FileShare.None))
            {
                input.CopyTo(output);
                output.Flush(true);
            }
            if (Md5Hex(temporary) != digest)
                throw new IOException("Could not verify the save revision: " + relativePath);
            File.SetLastWriteTimeUtc(temporary, File.GetLastWriteTimeUtc(source));
            File.Move(temporary, backup);
            Log("Saved " + origin + " revision: " + relativePath + " (" + digest + ").");
            return true;
        }
        finally
        {
            SafeDelete(temporary);
        }
    }

    static void ArchiveSaveBackups(string sourceDirectory, string savesDirectory, SyncStats stats)
    {
        string sourceRoot = sourceDirectory.TrimEnd('\\', '/');
        string savesRoot = savesDirectory.TrimEnd('\\', '/');
        foreach (string backup in Directory.GetFiles(sourceRoot, "*" + BakSuffix, SearchOption.AllDirectories))
        {
            string relative = backup.Substring(sourceRoot.Length).TrimStart('\\', '/');
            relative = relative.Substring(0, relative.Length - BakSuffix.Length);
            try
            {
                string current = Path.Combine(savesRoot, relative);
                if ((!File.Exists(current) || Md5Hex(backup) != Md5Hex(current))
                    && PreserveSaveRevision(backup, savesRoot, relative, "Documents-before-launch"))
                    stats.Revisions++;
                File.Delete(backup);
            }
            catch (Exception ex)
            {
                Log("WARNING: could not archive save backup " + relative + ": " + ex.Message);
                stats.Failed++;
            }
        }
    }

    static bool IsSaveStagingPath(string relativePath)
    {
        return relativePath.StartsWith(StagingName + "\\", StringComparison.OrdinalIgnoreCase);
    }

    static int ReadSaveLimit()
    {
        string path = Path.Combine(Path.Combine(BaseDir, "standalone_metadata"), "config.ini");
        string enabled = null;
        string maxSaves = null;
        bool inSaveSync = false;
        try
        {
            using (var stream = new FileStream(path, FileMode.Open, FileAccess.Read,
                                               FileShare.ReadWrite | FileShare.Delete))
            using (var reader = new StreamReader(stream, Encoding.UTF8))
            {
                string line;
                while ((line = reader.ReadLine()) != null)
                {
                    line = line.Trim();
                    if (line.Length == 0 || line[0] == '#' || line[0] == ';') continue;
                    if (line[0] == '[' && line.EndsWith("]", StringComparison.Ordinal))
                    {
                        inSaveSync = string.Equals(line, "[SaveSync]", StringComparison.OrdinalIgnoreCase);
                        continue;
                    }
                    if (!inSaveSync) continue;
                    int equals = line.IndexOf('=');
                    if (equals < 0) continue;
                    string key = line.Substring(0, equals).Trim();
                    string value = line.Substring(equals + 1).Trim();
                    if (string.Equals(key, "Enabled", StringComparison.OrdinalIgnoreCase)) enabled = value;
                    if (string.Equals(key, "MaxSaves", StringComparison.OrdinalIgnoreCase)) maxSaves = value;
                }
            }
        }
        catch (FileNotFoundException) { return 0; }
        catch (DirectoryNotFoundException) { return 0; }
        catch (Exception ex)
        {
            Log("WARNING: could not read config.ini. Syncing all profile saves: " + ex.Message);
            return 0;
        }

        if (!string.Equals(enabled, "true", StringComparison.OrdinalIgnoreCase)) return 0;
        int limit;
        if (int.TryParse(maxSaves, NumberStyles.None, CultureInfo.InvariantCulture, out limit) && limit > 0)
            return limit;

        Log("WARNING: invalid MaxSaves in config.ini. Using " + DefaultMaxSaves + ".");
        return DefaultMaxSaves;
    }

    static List<FileInfo> SelectProfileSaveFiles(string root, int limit)
    {
        var files = new List<FileInfo>();
        foreach (FileInfo file in new DirectoryInfo(root).GetFiles("*", SearchOption.AllDirectories))
        {
            string relative = file.FullName.Substring(root.Length).TrimStart(Path.DirectorySeparatorChar);
            if (IsSaveStagingPath(relative)) continue;
            if (relative.IndexOf(Path.DirectorySeparatorChar) < 0
                && relative.EndsWith(".ess.tmp", StringComparison.OrdinalIgnoreCase)) continue;
            files.Add(file);
        }

        if (limit == 0)
        {
            Log("Save limit off: selected all " + files.Count + " eligible profile file(s).");
            return files;
        }

        var candidates = new List<FileInfo>();
        var knownSaves = new List<FileInfo>();
        var companions = new Dictionary<string, FileInfo>(StringComparer.OrdinalIgnoreCase);
        string dialogueHistory = Path.Combine(root, "DialogueHistory") + Path.DirectorySeparatorChar;
        string conversationHistory = Path.Combine(root, "ConversationHistory") + Path.DirectorySeparatorChar;
        foreach (FileInfo file in files)
        {
            bool isDialogueHistory = string.Equals(file.Extension, ".json", StringComparison.OrdinalIgnoreCase)
                && (file.FullName.StartsWith(dialogueHistory, StringComparison.OrdinalIgnoreCase)
                    || file.FullName.StartsWith(conversationHistory, StringComparison.OrdinalIgnoreCase));
            if (CompanionExtensions.Contains(file.Extension) || isDialogueHistory)
                companions[file.FullName] = file;
            else if (SaveCompanions.ContainsKey(file.Extension))
                knownSaves.Add(file);
            else if (!file.Name.EndsWith(".tmp", StringComparison.OrdinalIgnoreCase)
                && !file.Name.EndsWith(".bak", StringComparison.OrdinalIgnoreCase)
                && !file.Name.EndsWith(BakSuffix, StringComparison.OrdinalIgnoreCase))
                candidates.Add(file);
        }
        // Count ordinary files individually when the profile uses an unfamiliar save format.
        if (knownSaves.Count > 0) candidates = knownSaves;
        int available = candidates.Count;
        if (available > limit)
        {
            candidates.Sort(delegate(FileInfo left, FileInfo right)
            {
                int newestFirst = right.LastWriteTimeUtc.CompareTo(left.LastWriteTimeUtc);
                return newestFirst != 0 ? newestFirst : StringComparer.Ordinal.Compare(left.FullName, right.FullName);
            });
            candidates.RemoveRange(limit, available - limit);
        }

        var selected = new List<FileInfo>();
        foreach (FileInfo save in candidates)
        {
            selected.Add(save);
            string[] extensions;
            if (!SaveCompanions.TryGetValue(save.Extension, out extensions)) continue;
            foreach (string extension in extensions)
            {
                FileInfo companion;
                if (companions.TryGetValue(Path.ChangeExtension(save.FullName, extension), out companion))
                    selected.Add(companion);
            }

            if (string.Equals(save.Extension, ".ess", StringComparison.OrdinalIgnoreCase))
            {
                // Dialogue History stores JSON under the profile's saves root, using the save's name.
                string relative = save.FullName.Substring(root.Length).TrimStart(Path.DirectorySeparatorChar);
                string historyFile = Path.ChangeExtension(relative, ".json");
                FileInfo history;
                if (companions.TryGetValue(Path.Combine(dialogueHistory, historyFile), out history))
                    selected.Add(history);
                if (companions.TryGetValue(Path.Combine(conversationHistory, historyFile), out history))
                    selected.Add(history);
            }
        }
        Log("Save limit " + limit + ": selected " + candidates.Count + " of " + available
            + " profile save(s), " + selected.Count + " file(s) including companions.");
        return selected;
    }

    static SyncStats SyncSavesBack(string srcDir, string dstDir, HashSet<string> docsOnly)
    {
        SyncStats st = new SyncStats();
        string srcRoot = srcDir.TrimEnd('\\', '/');
        string dstRoot = dstDir.TrimEnd('\\', '/');
        // Keep staging on the saves volume even when the saves folder is redirected.
        string stagingDir = Path.Combine(dstRoot, StagingName);
        Directory.CreateDirectory(dstRoot);

        foreach (string sf in Directory.GetFiles(srcRoot, "*", SearchOption.AllDirectories))
        {
            if (sf.EndsWith(BakSuffix, StringComparison.OrdinalIgnoreCase)) continue;
            string rel = sf.Substring(srcRoot.Length).TrimStart('\\', '/');
            if (docsOnly.Contains(rel)) continue;

            string finalDst = Path.Combine(dstRoot, rel);
            string staged = Path.Combine(stagingDir, rel);
            try
            {
                if (rel.IndexOf('\\') < 0 && rel.EndsWith(".ess.tmp", StringComparison.OrdinalIgnoreCase))
                {
                    if (new FileInfo(sf).Length == 0) File.Delete(sf);
                    else Log("Kept nonempty temporary save in Documents: " + rel);
                    continue;
                }

                if (!File.Exists(finalDst))
                {
                    if (!StageVerified(sf, staged, rel)) { st.Failed++; continue; }
                    Directory.CreateDirectory(Path.GetDirectoryName(finalDst));
                    File.Move(staged, finalDst);
                    if (RemoveSource(sf)) st.Added++; else st.Failed++;
                }
                else
                {
                    FileInfo source = new FileInfo(sf);
                    FileInfo target = new FileInfo(finalDst);
                    bool sameTimestamp = source.LastWriteTimeUtc == target.LastWriteTimeUtc;
                    if (source.Length == target.Length && Md5Hex(sf) == Md5Hex(finalDst))
                    {
                        if (!RemoveSource(sf)) st.Failed++;
                        else if (sameTimestamp) st.Unchanged++;
                        else st.Identical++;
                    }
                    else if (source.LastWriteTimeUtc >= target.LastWriteTimeUtc)
                    {
                        if (!StageVerified(sf, staged, rel)) { st.Failed++; continue; }
                        if (PreserveSaveRevision(finalDst, dstRoot, rel, "MO2")) st.Revisions++;
                        File.Replace(staged, finalDst, null);
                        if (RemoveSource(sf)) st.Updated++; else st.Failed++;
                    }
                    else
                    {
                        if (PreserveSaveRevision(sf, dstRoot, rel, "Documents")) st.Revisions++;
                        if (RemoveSource(sf)) st.Stale++; else st.Failed++;
                    }
                }
            }
            catch (Exception saveEx)
            {
                Log("WARNING: save sync failed for " + rel + ": " + saveEx.Message
                    + " — source preserved.");
                SafeDelete(staged);
                st.Failed++;
            }
#if MO2HB_TEST
            string dl = Environment.GetEnvironmentVariable("MO2HB_TEST_SYNC_DELAY_MS");
            int dms;
            if (!string.IsNullOrEmpty(dl) && int.TryParse(dl, out dms) && dms > 0)
                Thread.Sleep(dms);
#endif
        }

        return st;
    }

    // Restores injected files. Returns the pairs that could NOT be restored (for retry).
    //   backup present            -> copy back, delete backup
    //   backup absent, existed=0  -> original never existed: remove the injected copy
    //   backup absent, otherwise  -> nothing to restore; the file is never deleted
    static List<string[]> RestorePairs(List<string[]> pairs, string kind)
    {
        var left = new List<string[]>();
        foreach (string[] pair in pairs)
        {
            string dest    = pair[0];
            string backup  = pair[1];
            string existed = pair.Length > 2 ? pair[2] : "?";
            string name    = Path.GetFileName(dest);
            try
            {
                if (File.Exists(backup))
                {
                    File.Copy(backup, dest, true);
                    File.Delete(backup);
                    Log("Restored " + kind + ": " + name);
                }
                else if (existed == "0")
                {
                    SafeDelete(dest);
                    if (File.Exists(dest)) left.Add(pair);
                    else Log("Removed injected " + kind + ": " + name + " (no original existed).");
                }
                else
                {
                    Log("NOTE: no backup to restore for " + kind + " " + name
                        + " (original " + (existed == "1" ? "existed" : "unknown")
                        + ") — file left untouched.");
                }
            }
            catch (Exception ex)
            {
                Log("WARNING: " + kind + " restore failed for " + name + ": " + ex.Message);
                left.Add(pair);
            }
        }
        return left;
    }

    // The single end-of-cycle routine, used by both the normal exit path and recovery:
    // sync saves, clean artifacts, restore INI/AppData, then delete the state file.
    // The state file is kept (as SYNC_PENDING, listing only what is still unresolved) when
    // anything failed, so the next launch retries instead of leaving orphans behind.
    static bool FinalizeCycle(string stateFile, string savesSource, string savesTarget, string profileName,
                              List<string> docsOnlyList, List<string[]> iniPairs,
                              List<string[]> appDataPairs)
    {
        int failed = 0;
        if (!string.IsNullOrEmpty(savesTarget))
        {
            SyncStats st = new SyncStats();
            Stopwatch syncClock = Stopwatch.StartNew();
            try
            {
                if (!string.IsNullOrEmpty(savesSource) && Directory.Exists(savesSource))
                {
                    st = SyncSavesBack(savesSource, savesTarget,
                        new HashSet<string>(docsOnlyList, StringComparer.OrdinalIgnoreCase));
                    ArchiveSaveBackups(savesSource, savesTarget, st);
                }
            }
            catch (Exception ex)
            {
                Log("WARNING: save sync failed: " + ex.Message);
                st.Failed++;
            }
            string savesRoot = savesTarget.TrimEnd('\\', '/');
            if (!RemoveStagingDirectory(Path.Combine(savesRoot, StagingName))) st.Failed++;
            if (!RemoveStagingDirectory(Path.Combine(BackupRoot(savesRoot), RevisionStagingName))) st.Failed++;
            failed = st.Failed;
            Log((failed == 0 ? "Save sync complete: " : "Save sync needs recovery: ")
                + st.Added + " new, " + st.Updated + " updated, "
                + st.Unchanged + " unchanged, " + st.Identical + " identical, " + st.Stale
                + " stale, " + st.Revisions + " new backup revisions, " + st.Failed
                + " errors (" + syncClock.ElapsedMilliseconds + " ms).");
        }
        else
        {
            Log("Saves path missing or empty — skipping save sync.");
        }

        List<string[]> iniLeft = RestorePairs(iniPairs, "INI");
        List<string[]> adLeft  = RestorePairs(appDataPairs, "AppData");

        bool clean = failed == 0 && iniLeft.Count == 0 && adLeft.Count == 0;
        if (clean)
        {
            File.Delete(stateFile + ".tmp");
            File.Delete(stateFile);
        }
        else
        {
            try
            {
                WriteState(stateFile, "SYNC_PENDING", savesSource, savesTarget, profileName,
                           iniLeft, adLeft, docsOnlyList);
                Log("State kept as SYNC_PENDING for retry (" + failed + " save(s) failed, "
                    + (iniLeft.Count + adLeft.Count) + " file(s) not restored).");
            }
            catch (Exception ex)
            {
                Log("WARNING: could not rewrite state for retry: " + ex.Message);
            }
        }
        return clean;
    }

    // Used only when the state file cannot be read: restore whatever backups exist at the
    // known locations. Saves cannot be classified without the state and stay in place.
    static bool FallbackRestoreFromBackups(string docsPath, string appDataPath)
    {
        bool ok = true;
        string[] dirs = new string[] { docsPath, appDataPath };
        foreach (string d in dirs)
        {
            if (string.IsNullOrEmpty(d) || !Directory.Exists(d)) continue;
            foreach (string bak in Directory.GetFiles(d, "*" + BakSuffix, SearchOption.TopDirectoryOnly))
            {
                string dest = bak.Substring(0, bak.Length - BakSuffix.Length);
                try
                {
                    File.Copy(bak, dest, true);
                    File.Delete(bak);
                    Log("restored " + Path.GetFileName(dest) + " from orphaned backup.");
                }
                catch (Exception ex)
                {
                    Log("WARNING: restore from orphaned backup failed for "
                        + Path.GetFileName(dest) + ": " + ex.Message);
                    ok = false;
                }
            }
        }
        return ok;
    }

    // Completes an interrupted cycle. Always runs under the single-instance gate, so a state
    // file found here belongs to an owner that is no longer alive.
    // Uses the paths stored in the state, not the paths this build was compiled with.
    static bool RecoverIfNeeded(string stateFile, string bakedProfile, string docsPath, string appDataPath)
    {
        SafeDelete(stateFile + ".tmp");
        if (!RecoveryFileExists(stateFile)) return true;

        var fields = ReadState(stateFile);
        string status;
        if (!fields.TryGetValue("state", out status) || (status != "INJECTED" && status != "SYNC_PENDING")
            || !fields.ContainsKey("saves_source") || !fields.ContainsKey("saves_target"))
        {
            Log("WARNING: unreadable state file — restoring orphaned backups by scan; "
                + "saves in Documents cannot be classified and are left in place.");
            bool scanOk = FallbackRestoreFromBackups(docsPath, appDataPath);
            if (scanOk) File.Delete(stateFile);
            return scanOk;
        }

        Log("found state=" + fields["state"]);

        string storedProfile = fields.ContainsKey("profile_name") ? fields["profile_name"] : "";
        if (!string.IsNullOrEmpty(storedProfile)
            && !string.Equals(storedProfile, bakedProfile, StringComparison.OrdinalIgnoreCase))
        {
            Log("State was written for profile '" + storedProfile + "' (this build: '"
                + bakedProfile + "') — recovering with the stored paths.");
        }

        var docsOnlyList = new List<string>();
        string dosRaw = fields.ContainsKey("docs_only_saves") ? fields["docs_only_saves"] : "";
        if (!string.IsNullOrEmpty(dosRaw))
            foreach (string s in dosRaw.Split(';'))
                if (!string.IsNullOrEmpty(s)) docsOnlyList.Add(s);

        bool ok = FinalizeCycle(
            stateFile, fields["saves_source"], fields["saves_target"],
            storedProfile,
            docsOnlyList,
            ParsePairs(fields.ContainsKey("ini_pairs") ? fields["ini_pairs"] : ""),
            ParsePairs(fields.ContainsKey("appdata_pairs") ? fields["appdata_pairs"] : ""));

        Log(ok ? "Recovery complete." : "Recovery INCOMPLETE — state kept for retry.");
        return ok;
    }

    static void WriteSessionOwner(string sessionFile, string profile, string docs, string appData, string game)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(sessionFile));
        WriteAtomic(sessionFile,
            "{\n" +
            "  \"state_file\": \"" + JsonEscape(StateFile) + "\",\n" +
            "  \"profile\": \"" + JsonEscape(profile) + "\",\n" +
            "  \"documents\": \"" + JsonEscape(docs) + "\",\n" +
            "  \"appdata\": \"" + JsonEscape(appData) + "\",\n" +
            "  \"game\": \"" + JsonEscape(game) + "\"\n" +
            "}");
    }

    static bool RecoverPreviousLauncher(string sessionFile)
    {
        SafeDelete(sessionFile + ".tmp");
        if (!RecoveryFileExists(sessionFile)) return true;

        var owner = ReadState(sessionFile);
        string previousState = owner["state_file"];
        if (!Path.IsPathRooted(previousState)
            || !string.Equals(Path.GetFileName(previousState), StateName, StringComparison.OrdinalIgnoreCase))
            throw new IOException("Invalid launcher recovery record: " + sessionFile);
        if (!Directory.Exists(Path.GetDirectoryName(previousState)))
            throw new IOException("Previous standalone folder is unavailable: " + previousState);

        if (RecoveryFileExists(previousState))
        {
            Log("Recovering previous launcher session from " + previousState);
            WaitForOrphanedGame(owner["game"]);
            if (!RecoverIfNeeded(previousState, owner["profile"], owner["documents"], owner["appdata"]))
                return false;
        }
        File.Delete(sessionFile);
        return true;
    }

    [STAThread]
    static int Main(string[] args)
    {
        Mutex gate = null;
        bool haveGate = false;
        try
        {
            // The profile and game name can differ while their Windows data paths overlap.
            string mutexName = "Global\\MO2HB_Launcher_" + WindowsIdentity.GetCurrent().User.Value;
            gate = new Mutex(false, mutexName);
            bool abandoned;
            haveGate = Acquire(gate, 0, out abandoned);
            if (!haveGate)
            {
                using (var queue = new Mutex(false, mutexName + "_WAIT"))
                {
                    bool queueAbandoned;
                    if (!Acquire(queue, 0, out queueAbandoned))
                    {
                        Notify("A launch is already queued. Try again when it finishes.");
                        return 2;
                    }
                    try
                    {
                        Log("Waiting for the active standalone launcher to finish.");
                        haveGate = Acquire(gate, Timeout.Infinite, out abandoned);
                    }
                    finally { queue.ReleaseMutex(); }
                }
            }
            if (abandoned) Log("Previous launcher exited unexpectedly. Checking recovery.");

            string localAppData = GetLocalAppDataRoot();
            if (string.IsNullOrEmpty(localAppData))
                throw new IOException("Windows Local AppData is unavailable.");
            string sessionFile = Path.Combine(localAppData, "MO2_Hardlink_Builder", "launcher_session.json");
            return RunCycle(args, sessionFile);
        }
        catch (Exception ex)
        {
            Log("Launcher error: " + ex.Message);
            AbortWithError("Could not complete the launcher session. Check wrapper.log.");
            return 1;
        }
        finally
        {
            if (gate != null)
            {
                if (haveGate) gate.ReleaseMutex();
                gate.Dispose();
            }
        }
    }

    static int RunCycle(string[] args, string sessionFile)
    {
        bool isStealth      = {IS_STEALTH};
        bool usesPluginsTxt = {USES_PLUGINS_TXT};
        bool usesBethesdaIni = {USES_BETHESDA_INI};
        string mo2Profile   = @"{MO2_PROFILE_PATH}";
        string docsName     = "{DOCS_NAME}";
        string gameName     = "{GAME_NAME}";
        string appDataName  = "{APPDATA_NAME}";
        string iniPrefix    = "{INI_PREFIX}";   // e.g. "Skyrim", "Oblivion"

        string docsPath      = Path.Combine(GetDocumentsRoot(), "My Games", docsName);
        // Case-robust: MO2 uses lowercase 'saves', some systems create 'Saves'
        string mo2SavesPath  = FindDirectory(mo2Profile, new[] { "saves", "Saves" });
        string gameSavesPath = Path.Combine(docsPath, "Saves");
        string realAppDataPath = string.IsNullOrEmpty(appDataName)
            ? "" : Path.Combine(GetLocalAppDataRoot(), appDataName);

        Phase = "Recovery: ";
        bool recoveryOk;
        try
        {
            recoveryOk = RecoverPreviousLauncher(sessionFile);
            if (recoveryOk)
            {
                WaitForOrphanedGame(gameName);
                recoveryOk = RecoverIfNeeded(StateFile, mo2Profile, docsPath, realAppDataPath);
            }
        }
        catch (Exception ex)
        {
            Log("exception: " + ex.Message);
            recoveryOk = false;
        }
        Phase = "";
        if (!recoveryOk)
        {
            AbortWithError(
                "The last session could not be recovered. Check wrapper.log, then try again.");
            return 1;
        }

        string saDir     = BaseDir;
        string selfName  = Path.GetFileNameWithoutExtension(
                               Assembly.GetEntryAssembly().Location);
        string origExe   = Path.Combine(saDir, "_" + selfName + "_original.exe");

        if (!File.Exists(origExe))
        {
            AbortWithError("Game executable missing: " + origExe + "\n\nRun Build again.");
            return 1;
        }

        // Include the resolved paths when diagnosing a mismatched profile.
        Log("DIAG | mo2Profile    : " + mo2Profile);
        Log("DIAG | mo2SavesPath  : " + mo2SavesPath + " (exists=" + Directory.Exists(mo2SavesPath) + ")");
        Log("DIAG | docsPath      : " + docsPath);
        Log("DIAG | gameSavesPath : " + gameSavesPath + " (exists=" + Directory.Exists(gameSavesPath) + ")");

        List<string[]> iniPairs     = new List<string[]>();
        List<string[]> appDataPairs = new List<string[]>();
        List<string>   docsOnlySaves = new List<string>();
        string profileAppData = mo2Profile;
        bool doAppData = isStealth && usesPluginsTxt && !string.IsNullOrEmpty(appDataName);

        // ---- Validation: everything that can abort the launch is checked BEFORE any file
        // ---- is touched, so an abort never leaves injected files behind.
        if (isStealth)
        {
            if (!Directory.Exists(mo2Profile))
            {
                AbortWithError(
                    "MO2 profile folder not found:\n" + mo2Profile + "\n\nSelect the profile in MO2 and rebuild.");
                return 1;
            }

            if (doAppData)
            {
                // The only source is the MO2 profile root (MO2 stores plugins.txt/loadorder.txt
                // there). There is deliberately no fallback to a stale copy.
                if (!File.Exists(Path.Combine(profileAppData, "plugins.txt")))
                {
                    AbortWithError(
                        "plugins.txt is missing from the MO2 profile. Save the plugin list in MO2, then try again.");
                    return 1;
                }
            }
            else if (!usesPluginsTxt)
            {
                Log("AppData injection: skipped (non-Bethesda game — no plugins.txt).");
            }
        }

        // ---- Plan: what will be injected, and whether an original exists for each target.
        if (isStealth)
        {
            if (!usesBethesdaIni)
            {
                Log("INI injection: skipped (non-Bethesda game).");
            }
            else
            {
                foreach (string mo2Ini in Directory.GetFiles(
                    mo2Profile, "*.ini", SearchOption.TopDirectoryOnly))
                {
                    string dest   = Path.Combine(docsPath, Path.GetFileName(mo2Ini));
                    string backup = dest + BakSuffix;
                    bool existed  = File.Exists(dest) || File.Exists(backup);
                    iniPairs.Add(new string[] { dest, backup, existed ? "1" : "0" });
                }
            }

            if (doAppData)
            {
                string[] appDataFiles = new string[] { "plugins.txt", "loadorder.txt" };
                foreach (string fileName in appDataFiles)
                {
                    if (!File.Exists(Path.Combine(profileAppData, fileName))) continue;
                    string dest   = Path.Combine(realAppDataPath, fileName);
                    string backup = dest + BakSuffix;
                    bool existed  = File.Exists(dest) || File.Exists(backup);
                    appDataPairs.Add(new string[] { dest, backup, existed ? "1" : "0" });
                }
            }

            // Documents-only saves (present in Documents but absent from MO2): stay in
            // Documents and are never synced to MO2. Recovery has already synced any save
            // left by an interrupted session, so only genuine outsiders are classified here.
            if (Directory.Exists(gameSavesPath))
            {
                try
                {
                    var mo2SaveRels = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                    if (Directory.Exists(mo2SavesPath))
                    {
                        foreach (string msf in Directory.GetFiles(mo2SavesPath, "*", SearchOption.AllDirectories))
                        {
                            string relative = msf.Substring(mo2SavesPath.Length).TrimStart(Path.DirectorySeparatorChar);
                            if (!IsSaveStagingPath(relative)) mo2SaveRels.Add(relative);
                        }
                    }
                    foreach (string dsf in Directory.GetFiles(gameSavesPath, "*", SearchOption.AllDirectories))
                    {
                        if (dsf.EndsWith(BakSuffix, StringComparison.OrdinalIgnoreCase))
                            continue;
                        string rel = dsf.Substring(gameSavesPath.Length).TrimStart(Path.DirectorySeparatorChar);
                        if (!mo2SaveRels.Contains(rel))
                            docsOnlySaves.Add(rel);
                    }
                    if (docsOnlySaves.Count > 0)
                        Log("Pre-launch: " + docsOnlySaves.Count + " Documents-only save(s) identified for preservation.");
                }
                catch (Exception ex)
                {
                    Log("WARNING: Documents-only save scan failed: " + ex.Message);
                }
            }

            // Write-ahead: the state (with the full plan and the Documents-only list) exists
            // BEFORE the first file is touched, so a kill at any later point is recoverable.
            try
            {
                WriteSessionOwner(sessionFile, mo2Profile, docsPath, realAppDataPath, gameName);
                WriteState(StateFile, "INJECTED", gameSavesPath, mo2SavesPath, mo2Profile,
                           iniPairs, appDataPairs, docsOnlySaves);
                Log("State: INJECTED written.");
            }
            catch (Exception ex)
            {
                Log("Could not write recovery state: " + ex.Message);
                AbortWithError("Cannot save recovery data. Check folder permissions and try again.");
                return 1;
            }
        }

        int exitCode = 0;
        Process proc = null;
        string abortMessage = null;
        try
        {
            if (isStealth)
            {
                // Inject INI files.
                try
                {
                    if (iniPairs.Count > 0) Directory.CreateDirectory(docsPath);
                    foreach (string[] pair in iniPairs)
                    {
                        string dest    = pair[0];
                        string backup  = pair[1];
                        string iniName = Path.GetFileName(dest);
                        string mo2Ini  = Path.Combine(mo2Profile, iniName);

                        if (File.Exists(dest))
                        {
                            // An existing backup is the older, truer original — never overwrite it
                            // with the current (possibly already injected) content.
                            if (File.Exists(backup)) Log("Backup already present, kept: " + iniName);
                            else
                            {
                                File.Copy(dest, backup, false);
                                Log("Backed up: " + iniName);
                            }
                        }

                        // If this is the Custom INI, patch sLocalSavePath → Saves\
                        // MO2 writes its own redirect into this file pointing back to the MO2
                        // saves folder. In standalone mode (no MO2 VFS), we redirect to
                        // Documents/Saves/ instead so the injection target is consistent.
                        if (string.Equals(iniName, iniPrefix + "Custom.ini",
                                          StringComparison.OrdinalIgnoreCase))
                        {
                            try
                            {
                                string[] lines = File.ReadAllLines(mo2Ini);
                                var patched = new System.Text.StringBuilder();
                                bool inGeneral = false;
                                bool savePathWritten = false;
                                foreach (string ln in lines)
                                {
                                    string trimmed = ln.Trim();
                                    if (trimmed.StartsWith("["))
                                        inGeneral = trimmed.Equals("[General]",
                                            StringComparison.OrdinalIgnoreCase);
                                    // Strip any existing sLocalSavePath
                                    if (inGeneral && trimmed.StartsWith("sLocalSavePath=",
                                        StringComparison.OrdinalIgnoreCase))
                                        continue;
                                    patched.AppendLine(ln);
                                    // Inject our redirect right after [General]
                                    if (inGeneral && !savePathWritten &&
                                        trimmed.Equals("[General]",
                                            StringComparison.OrdinalIgnoreCase))
                                    {
                                        patched.AppendLine("sLocalSavePath=Saves\\");
                                        savePathWritten = true;
                                    }
                                }
                                if (!savePathWritten)
                                {
                                    patched.Insert(0, "[General]\r\nsLocalSavePath=Saves\\\r\n");
                                }
                                File.WriteAllText(dest, patched.ToString(),
                                    System.Text.Encoding.UTF8);
                                Log("Injected MO2 INI (patched sLocalSavePath): " + iniName);
                            }
                            catch (Exception pex)
                            {
                                // Patch failed — fall back to raw copy so launch still proceeds
                                File.Copy(mo2Ini, dest, true);
                                Log("Injected MO2 INI (patch failed, raw copy): " + iniName
                                    + " — " + pex.Message);
                            }
                        }
                        else
                        {
                            File.Copy(mo2Ini, dest, true);
                            Log("Injected MO2 INI: " + iniName);
                        }
                    }
                }
                catch (Exception ex)
                {
                    Log("Could not apply MO2 settings: " + ex.Message);
                    abortMessage = "Could not apply MO2 settings. Check wrapper.log, then try again.";
                }

                // Inject plugins.txt and loadorder.txt into AppData.
                if (abortMessage == null && appDataPairs.Count > 0)
                {
                    try
                    {
                        Directory.CreateDirectory(realAppDataPath);
                        foreach (string[] pair in appDataPairs)
                        {
                            string dest     = pair[0];
                            string backup   = pair[1];
                            string fileName = Path.GetFileName(dest);
                            string src      = Path.Combine(profileAppData, fileName);

                            if (File.Exists(dest))
                            {
                                if (File.Exists(backup)) Log("Backup already present, kept: " + fileName);
                                else
                                {
                                    File.Copy(dest, backup, false);
                                    Log("Backed up AppData: " + fileName);
                                }
                            }
                            File.Copy(src, dest, true);
                            Log("Injected AppData: " + fileName);
                        }
                    }
                    catch (Exception ex)
                    {
                        Log("Could not apply the MO2 plugin list: " + ex.Message);
                        abortMessage = "Could not apply the MO2 plugin list. Check wrapper.log, then try again.";
                    }
                }

                // Copy profile saves into the location the game reads.
                if (abortMessage == null)
                {
                    if (Directory.Exists(mo2SavesPath))
                    {
                        try
                        {
                            Stopwatch injectionClock = Stopwatch.StartNew();
                            List<FileInfo> selected = SelectProfileSaveFiles(mo2SavesPath, ReadSaveLimit());
                            Directory.CreateDirectory(gameSavesPath);
                            int injectedSaves = 0;
                            foreach (FileInfo save in selected)
                            {
                                string sf = save.FullName;
                                string rel = sf.Substring(mo2SavesPath.Length).TrimStart(Path.DirectorySeparatorChar);
                                string dst = Path.Combine(gameSavesPath, rel);
                                if (!File.Exists(dst))
                                {
                                    Directory.CreateDirectory(Path.GetDirectoryName(dst));
                                    File.Copy(sf, dst, false);
                                    injectedSaves++;
                                }
                                else
                                {
                                    // Back up the existing Documents save (removed again at cycle end)
                                    string dstBak = dst + BakSuffix;
                                    if (!File.Exists(dstBak))
                                    {
                                        File.Copy(dst, dstBak, false);
                                        Log("Pre-launch backup of existing save: " + Path.GetFileName(dst));
                                    }
                                }
                            }
                            Log("Save injection copied " + injectedSaves + " of " + selected.Count
                                + " selected file(s) to Documents/Saves (" + injectionClock.ElapsedMilliseconds + " ms).");
                        }
                        catch (Exception ex)
                        {
                            Log("WARNING: Save injection failed: " + ex.Message);
                        }
                    }
                    else
                    {
                        Log("Save injection: MO2 saves folder not found — skipping.");
                    }
                }
            }

            if (abortMessage == null)
            {
                Log("Launching: " + origExe + " [" + gameName + "]");
                ProcessStartInfo psi = new ProcessStartInfo();
                psi.FileName         = origExe;
                psi.Arguments        = string.Join(" ", args);
                psi.UseShellExecute  = false;
                psi.WorkingDirectory = saDir;

                proc = Process.Start(psi);
                if (proc != null)
                {
                    proc.WaitForExit();
                    exitCode = proc.ExitCode;
                    Log("Loader/Launcher exited. Code: " + exitCode.ToString());

                    // A separate loader can exit before the game starts.
                    if (!string.IsNullOrEmpty(gameName)
                        && !string.Equals(selfName, gameName, StringComparison.OrdinalIgnoreCase))
                    {
                        bool gameFound = false;
                        // Wait up to 15 seconds for the game process to spawn (loaders can be slow)
                        for (int i = 0; i < 30; i++)
                        {
                            List<Process> gameProcs = FindGameProcesses(gameName);
                            if (gameProcs.Count > 0)
                            {
                                gameFound = true;
                                Log("Detected game process: " + gameName + ". Waiting for it to exit...");
                                foreach (Process gp in gameProcs)
                                {
                                    try { gp.WaitForExit(); } catch { }
                                }
                                Log("Game process exited.");
                                break;
                            }
                            Thread.Sleep(500);
                        }
                        if (!gameFound)
                        {
                            Log("WARNING: Loader exited but game process '" + gameName + "' was not found.");
                        }
                    }
                }
            }
        }
        catch (Exception ex)
        {
            Log("ERROR: Launch failed: " + ex.Message);
            exitCode = -1;
        }
        finally
        {
            // Runs on every exit path (normal exit, killed game, injection/launch failure).
            // SYNC_PENDING is written first: a kill during the sync below is recovered on
            // the next launch.
            if (isStealth)
            {
                try
                {
                    WriteState(StateFile, "SYNC_PENDING", gameSavesPath, mo2SavesPath, mo2Profile,
                               iniPairs, appDataPairs, docsOnlySaves);
                    Log("State: SYNC_PENDING written.");
                }
                catch (Exception ex)
                {
                    Log("WARNING: failed to write SYNC_PENDING state: " + ex.Message);
                }

                if (FinalizeCycle(StateFile, gameSavesPath, mo2SavesPath, mo2Profile,
                                  docsOnlySaves, iniPairs, appDataPairs))
                    File.Delete(sessionFile);
                else
                {
                    Notify("Some saves or settings still need recovery. Check wrapper.log.");
                    if (exitCode == 0) exitCode = 1;
                }
            }
        }

        if (abortMessage != null)
        {
            AbortWithError(abortMessage);
            return 1;
        }
        return exitCode;
    }
}
"""


def write_launch_instructions(standalone_path, profile_name: str, game_name: str,
                              known_loaders: list, game_exe: str, launcher_type: str | None) -> bool:
    """Write the launcher name and profile to HOW TO LAUNCH.txt."""
    sa_path = Path(standalone_path)
    names = [*known_loaders, game_exe]
    if launcher_type == "BAT":
        launch_file = next((Path(name).with_suffix(".bat").name for name in names
                            if name and (sa_path / Path(name).with_suffix(".bat")).is_file()), None)
    elif launcher_type == "None":
        launch_file = None
    else:
        launch_file = next((name for name in names if name and (sa_path / name).is_file()), None)

    lines = [f"{game_name} · MO2 profile {profile_name}", ""]
    if launch_file:
        lines.append(f"To play, run {launch_file}.")
        if launcher_type == "BAT":
            lines.append("The .bat launcher starts the game without MO2 save or settings sync.")
        elif launcher_type == "EXE":
            lines.append("The launcher syncs saves and settings with this MO2 profile.")
    else:
        lines.append("Launcher not found. Check the game files, then run Build again.")
    try:
        (sa_path / "HOW TO LAUNCH.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return True
    except OSError as e:
        logger.error("Failed to write launch instructions: %s", e)
        return False


def write_steam_appid(standalone_path: str, appid: str) -> bool:
    """Writes steam_appid.txt to the standalone root."""
    try:
        dest = Path(standalone_path) / "steam_appid.txt"
        with open(dest, "w", encoding="utf-8") as f:
            f.write(str(appid))
        logger.info("steam_appid.txt written: %s", appid)
        return True
    except Exception as e:
        logger.error("Failed to write steam_appid.txt: %s", e)
        return False


def _find_csc() -> str | None:
    """Searches .NET Framework paths in priority order and returns the csc.exe path, or None."""
    for path in _CSC_SEARCH_PATHS:
        if os.path.isfile(path):
            logger.info("csc.exe found: %s", path)
            return path
    logger.warning("csc.exe not found — falling back to .bat for all wrappers.")
    return None


def _generate_cs_source(
    is_stealth: bool,
    mo2_profile_path: str,
    docs_name: str,
    game_name: str,
    appdata_name: str = "",
    ini_prefix: str = "",
    uses_plugins_txt: bool = True,
    uses_bethesda_ini: bool = True,
) -> str:
    """Injects runtime values into the C# template via str.replace()."""
    src = _CS_TEMPLATE
    src = src.replace("{DEFAULT_MAX_SAVES}", str(DEFAULT_MAX_SAVES))
    src = src.replace("{IS_STEALTH}", "true" if is_stealth else "false")
    src = src.replace("{USES_PLUGINS_TXT}", "true" if uses_plugins_txt else "false")
    src = src.replace("{USES_BETHESDA_INI}", "true" if uses_bethesda_ini else "false")
    src = src.replace("{MO2_PROFILE_PATH}", mo2_profile_path)
    src = src.replace("{DOCS_NAME}", docs_name)
    src = src.replace("{GAME_NAME}", game_name)
    src = src.replace("{APPDATA_NAME}", appdata_name)
    src = src.replace("{INI_PREFIX}", ini_prefix)
    return src


def _compile_launcher(csc_path: str, sa_path: Path, target_name: str, cs_src: str) -> bool:
    """
    Writes cs_src to a temp .cs file and compiles it to target_name using csc.exe.
    The .cs source is always deleted in the finally block regardless of outcome.
    Compiler stderr is written to the audit log on a non-zero exit code.
    Returns True on success.
    """
    target_path = sa_path / target_name
    cs_path = sa_path / (Path(target_name).stem + "_launcher_src.cs")
    try:
        cs_path.write_text(cs_src, encoding="utf-8")
        result = subprocess.run(
            [csc_path, "/target:winexe", f"/out:{target_path}", str(cs_path)],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            audit_logger.warning(
                "csc.exe compile failed for %s (rc=%d):\n%s",
                target_name, result.returncode, result.stderr.strip(),
            )
            return False
        logger.info("Compiled launcher: %s", target_name)
        return True
    except Exception as e:
        logger.error("Compile exception for %s: %s", target_name, e)
        return False
    finally:
        try:
            if cs_path.exists():
                cs_path.unlink()
        except Exception as e:
            logger.warning("Failed to delete .cs source %s: %s", cs_path.name, e)


def wrap_loaders(
    standalone_path: str,
    known_loaders: list,
    game_exe: str = "",
    progress_callback=None,
    is_stealth: bool = True,
    mo2_profile_path: str = "",
    docs_name: str = "",
    appdata_name: str = "",
    ini_prefix: str = "",
    uses_plugins_txt: bool = True,
    uses_bethesda_ini: bool = True,
) -> dict:
    """
    Renames original loader EXEs and compiles a C# stealth launcher in their place
    using csc.exe. Falls back to .bat if csc.exe is unavailable or compilation fails.
    No pre-compiled binary is required or distributed.

    Returns {"hijacked": int, "exe_wrappers": int, "bat_wrappers": int}.
    """
    sa_path = Path(standalone_path)
    csc_path = _find_csc()

    game_name = Path(game_exe).stem if game_exe else ""

    result = {"hijacked": 0, "exe_wrappers": 0, "bat_wrappers": 0}

    candidates = list(known_loaders)
    if game_exe and game_exe not in candidates:
        candidates.append(game_exe)

    # Determine the primary target (first one that exists) to avoid wrapping base game under SKSE
    primary_target = None
    for target_name in candidates:
        if not target_name:
            continue
        if (sa_path / target_name).exists() or (sa_path / f"_{Path(target_name).stem}_original.exe").exists():
            primary_target = target_name
            break

    total = len(candidates)
    for idx, target_name in enumerate(candidates):
        if not target_name:
            continue

        target_path = sa_path / target_name
        original_name = f"_{Path(target_name).stem}_original.exe"
        original_path = sa_path / original_name

        if target_name != primary_target:
            # Un-wrap secondary EXEs so SKSE can read their version info
            if original_path.exists():
                try:
                    subprocess.run(["attrib", "-h", str(original_path)], check=False, capture_output=True)
                    if target_path.exists():
                        target_path.unlink()
                    original_path.rename(target_path)
                    logger.info("Restored secondary EXE to original state: %s", target_name)
                except Exception as e:
                    logger.warning("Failed to restore secondary EXE %s: %s", target_name, e)
            continue

        # 3-state check: FRESH (first run), REWRAP (re-deploy), SKIP (not found)
        if target_path.exists() and not original_path.exists():
            # FRESH: first-time hijack — rename original EXE
            try:
                target_path.rename(original_path)
                result["hijacked"] += 1
                logger.info("Renamed original: %s → %s", target_name, original_name)
            except Exception as e:
                logger.error("Failed to rename %s: %s", target_name, e)
                continue
        elif original_path.exists():
            # REWRAP: already renamed in a prior build — re-deploy wrapper
            result["hijacked"] += 1
            if target_path.exists():
                # Remove stale wrapper so compiler/copy writes fresh
                try:
                    target_path.unlink()
                except Exception as e:
                    logger.warning("Could not remove stale wrapper %s: %s", target_name, e)
        else:
            # SKIP: neither target nor original exists in standalone
            logger.debug("Skipping %s — not found in standalone.", target_name)
            continue

        # Deploy wrapper (EXE via csc, or .bat fallback)
        bat_path = sa_path / (Path(target_name).stem + ".bat")
        compiled = False

        if csc_path:
            cs_src = _generate_cs_source(
                is_stealth=is_stealth,
                mo2_profile_path=mo2_profile_path,
                docs_name=docs_name,
                game_name=game_name or Path(target_name).stem,
                appdata_name=appdata_name,
                ini_prefix=ini_prefix,
                uses_plugins_txt=uses_plugins_txt,
                uses_bethesda_ini=uses_bethesda_ini,
            )
            compiled = _compile_launcher(csc_path, sa_path, target_name, cs_src)

        if compiled:
            result["exe_wrappers"] += 1
            # Remove any old .bat from a previous fallback run
            try:
                if bat_path.exists():
                    bat_path.unlink()
            except Exception as e:
                logger.warning("Could not remove stale .bat %s: %s", bat_path.name, e)
        elif _deploy_bat_fallback(sa_path / target_name, original_name):
            result["bat_wrappers"] += 1
            logger.info("Deployed .bat fallback for: %s", target_name)

        # Hide original EXE — log failure at WARNING, never silently ignore it
        try:
            subprocess.run(
                ["attrib", "+h", str(original_path)],
                check=False, capture_output=True,
            )
        except Exception as e:
            logger.warning("Failed to hide original EXE %s: %s", original_name, e)

        if progress_callback:
            progress_callback(int(((idx + 1) / total) * 100))

    logger.info(
        "EXE wrapping complete: %d hijacked, %d EXE wrappers, %d .bat wrappers.",
        result["hijacked"], result["exe_wrappers"], result["bat_wrappers"],
    )
    return result


def _deploy_bat_fallback(wrapper_path: Path, original_name: str) -> bool:
    """Writes a minimal .bat launcher pointing to the renamed original EXE."""
    try:
        bat_path = wrapper_path.with_suffix(".bat")
        with open(bat_path, "w", encoding="utf-8") as f:
            f.write("@echo off\n")
            f.write("echo Launching game...\n")
            f.write(f'start "" "%~dp0{original_name}" %*\n')
        return True
    except OSError as e:
        logger.error("Failed to write .bat fallback: %s", e)
        return False
