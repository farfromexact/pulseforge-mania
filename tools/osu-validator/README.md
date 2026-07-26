# PulseForge osu! validator sidecar

This optional .NET 8 CLI uses the pinned official `ppy.osu.Game` and
`ppy.osu.Game.Rulesets.Mania` packages to decode an exported beatmap and
calculate osu!mania star difficulty. The Python backend works without it and
reports the sidecar as unavailable.

Build it from the repository root with either a system SDK or the project-local
SDK:

```powershell
dotnet build ".\tools\osu-validator\PulseForge.OsuValidator.csproj" `
  --configuration Release

# Project-local SDK:
& ".\.tools\dotnet\dotnet.exe" build `
  ".\tools\osu-validator\PulseForge.OsuValidator.csproj" `
  --configuration Release
```

Protocol:

```text
PulseForge.OsuValidator --json C:\path\chart.osu
```

The process writes one JSON object to stdout:

```json
{
  "valid": true,
  "errors": [],
  "warnings": [],
  "star_rating": 2.34,
  "calculator_version": "ppy.osu.Game/2026.621.0"
}
```

Set `PULSEFORGE_OSU_VALIDATOR` to an alternative compatible executable or
command. Otherwise the backend first looks for a self-contained `win-x64`
publish, then the release DLL. The DLL can be launched by a project-local SDK
at `.tools/dotnet/dotnet.exe`; a globally installed `dotnet` is not required.
