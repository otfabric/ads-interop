// SPDX-License-Identifier: MIT
using Microsoft.Extensions.Logging;

namespace AdsInterop;

/// <summary>
/// What the router says about its connections with Secure ADS. A server prints
/// each one: that it accepted it, from whom, or that it rejected it, and why. A
/// client keeps why its own failed. The router has no other way to tell than its
/// log. Everything else it logs is dropped.
/// </summary>
sealed class Connections : ILoggerFactory, ILogger
{
    const string Accepted = "Secure ADS connection from remote system '{NetId}' (HostName:";
    const string Rejected = "Secure ADS connection from '{EndPoint}' rejected:";

    const string Failed = "Secure ADS connection to RemoteSystem '{Address}' failed";

    /// <summary>Why the connection of a client failed, or null.</summary>
    public string? Failure { get; private set; }

    public void Log<TState>(LogLevel level, EventId id, TState state, Exception? exception, Func<TState, Exception?, string> formatter)
    {
        if (state is not IEnumerable<KeyValuePair<string, object?>> pairs) return;
        var values = pairs.GroupBy(p => p.Key).ToDictionary(g => g.Key, g => g.First().Value?.ToString());
        var text = values.GetValueOrDefault("{OriginalFormat}") ?? "";
        if (text.StartsWith(Accepted, StringComparison.Ordinal))
            Program.Print(new { @event = "connection", accepted = true, netId = values.GetValueOrDefault("NetId"), certificate = values.GetValueOrDefault("Subject"), reason = (string?)null });
        else if (text.StartsWith(Rejected, StringComparison.Ordinal))
            Program.Print(new { @event = "connection", accepted = false, netId = (string?)null, certificate = (string?)null, reason = values.GetValueOrDefault("Reason") });
        else if (text.StartsWith(Failed, StringComparison.Ordinal))
            Failure ??= values.GetValueOrDefault("Reason");
    }

    public bool IsEnabled(LogLevel level) => level != LogLevel.None;
    public IDisposable? BeginScope<TState>(TState state) where TState : notnull => null;
    public ILogger CreateLogger(string category) => this;
    public void AddProvider(ILoggerProvider provider) { }
    public void Dispose() { }
}
