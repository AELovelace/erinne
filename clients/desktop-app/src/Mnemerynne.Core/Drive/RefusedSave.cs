namespace Mnemerynne.Core.Drive;

/// <summary>
/// A save the server refused (403: a live task list, a read-only library, rights taken away). The edit isn't lost
/// and the drive doesn't stay out of step:
/// 1. the edited file is copied OUT of the drive, into "<drive> (not saved)" beside it (inside the drive it would
///    just go up again as a new file), named "<name> (not saved, <why> <date>).ext";
/// 2. the drive's file goes back to the server's version (Refresh: its bytes come down again when opened) and is
///    marked read-only;
/// 3. the status line says what happened and what to do instead.
/// </summary>
public static class RefusedSave
{
    /// <summary>Why it was refused, in the words the name and status use.</summary>
    public static string Why(RemoteItem? server) => server?.LiveTasklist == true ? "live task list" : "read-only";

    /// <summary>"Budget (not saved, read-only 2026-12-01).xlsx", with a number added if that's taken.</summary>
    public static string AsideName(string name, string why, DateTime today, Func<string, bool> taken)
    {
        var ext = Path.GetExtension(name);
        var stem = Path.GetFileNameWithoutExtension(name);
        for (var n = 1; ; n++)
        {
            var candidate = n == 1 ? $"{stem} (not saved, {why} {today:yyyy-MM-dd}){ext}"
                                   : $"{stem} (not saved, {why} {today:yyyy-MM-dd} {n}){ext}";
            if (!taken(candidate))
                return candidate;
        }
    }

    /// <summary>The status line shown in the app (and logged).</summary>
    public static string Message(string name, RemoteItem? server) =>
        server?.LiveTasklist == true
            ? $"{name} is a live task list: change it on the Tasklists page."
            : $"{name} is read-only: your edit wasn't saved (a copy is in the \"not saved\" folder).";

    /// <summary>
    /// Do steps 1 and 2 for the drive's file <paramref name="rel"/>. <paramref name="server"/> is the file as the
    /// server has it now (null when it's gone: then the change feed removes it). Returns where the copy went.
    /// </summary>
    public static string Keep(IPlaceholders disk, DriveState state, string rel, DriveId id, RemoteItem? server,
                              string notSavedFolder, DateTime today)
    {
        Directory.CreateDirectory(notSavedFolder);
        var name = DriveNames.NameOf(rel);
        var aside = Path.Combine(notSavedFolder, AsideName(name, Why(server), today, n => File.Exists(Path.Combine(notSavedFolder, n))));
        disk.CopyOut(rel, aside);                              // the person's edit, safe outside the drive
        if (server is not null)
        {
            disk.Refresh(rel, server);                         // back to the server's version (downloaded again on open)
            disk.SetWritable(rel, server.CanWrite);            // and read-only, so it isn't edited by mistake again
            state.SetSha(id.Kind, id.Id, server.Sha256 ?? "");
        }
        return aside;
    }
}
