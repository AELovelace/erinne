namespace Mnemerynne.Core;

/// <summary>
/// The badges on the app's name button, as the site's own bar shows them (_nav.html, hidden in the app): one for
/// unread messages plus proposals waiting, and the rose "🎯 N" for what's left on today's hit list (Doll's "cute
/// diamond ring", lost in 0.2.06). The site puts the hit-list count on more than one menu link (the "🎯 Today's hit
/// list" link and the Tasklists tab), so it's never summed into the first badge (0.2.06 counted it twice there).
/// </summary>
public static class NavBadges
{
    /// <summary>The whole number in a badge's text ("3", "🎯 3"); 0 when there's none.</summary>
    public static int Number(string? text)
    {
        var digits = new string((text ?? "").Where(char.IsAsciiDigit).ToArray());   // drops "🎯 " and spaces
        return int.TryParse(digits, out var n) ? n : 0;
    }

    /// <summary>The first badge: <paramref name="unread"/> (messages) + every menu badge that isn't the hit list's.</summary>
    public static int Total(string? unread, IEnumerable<(string Badge, string Kind)> badges) =>
        Number(unread) + badges.Where(b => b.Kind != "hitlist").Sum(b => Number(b.Badge));

    /// <summary>
    /// The 🎯 badge: the count the site's bar badge carries (#nav-hitlist data-open), or else the menu's hit-list
    /// badges (they all show the same count, so the largest, never their sum). 0: no badge.
    /// </summary>
    public static int HitList(int barCount, IEnumerable<(string Badge, string Kind)> badges) =>
        barCount > 0 ? barCount
                     : badges.Where(b => b.Kind == "hitlist").Select(b => Number(b.Badge)).DefaultIfEmpty(0).Max();
}
