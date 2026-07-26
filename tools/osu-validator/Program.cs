using System.Text.Json;
using osu.Game.Beatmaps;
using osu.Game.Beatmaps.Formats;
using osu.Game.Rulesets;
using osu.Game.Rulesets.Mania;

const string calculatorVersion = "ppy.osu.Game/2026.621.0";

static void emit(object payload)
{
    Console.WriteLine(JsonSerializer.Serialize(payload, new JsonSerializerOptions
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
    }));
}

try
{
    string? path = null;
    if (args.Length == 2 && args[0] == "--json")
        path = args[1];
    else if (args.Length == 1)
        path = args[0];

    if (string.IsNullOrWhiteSpace(path))
    {
        emit(new
        {
            valid = false,
            errors = new[] { "Usage: PulseForge.OsuValidator --json <chart.osu>" },
            warnings = Array.Empty<string>(),
            starRating = (double?)null,
            calculatorVersion,
        });
        return 2;
    }

    string fullPath = Path.GetFullPath(path);
    if (!File.Exists(fullPath))
    {
        emit(new
        {
            valid = false,
            errors = new[] { $"Beatmap file does not exist: {fullPath}" },
            warnings = Array.Empty<string>(),
            starRating = (double?)null,
            calculatorVersion,
        });
        return 2;
    }

    Decoder.RegisterDependencies(new AssemblyRulesetStore());
    var working = new FlatWorkingBeatmap(fullPath);
    if (working.Beatmap.BeatmapInfo.Ruleset.OnlineID != 3)
        throw new InvalidDataException("Beatmap mode is not osu!mania.");

    var ruleset = new ManiaRuleset();
    var attributes = ruleset.CreateDifficultyCalculator(working).Calculate();
    emit(new
    {
        valid = true,
        errors = Array.Empty<string>(),
        warnings = Array.Empty<string>(),
        starRating = attributes.StarRating,
        calculatorVersion,
    });
    return 0;
}
catch (Exception exception)
{
    emit(new
    {
        valid = false,
        errors = new[] { exception.Message },
        warnings = Array.Empty<string>(),
        starRating = (double?)null,
        calculatorVersion,
    });
    return 1;
}
