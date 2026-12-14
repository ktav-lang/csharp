using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;

using NUnit.Framework;

namespace Ktav.Tests;

/// <summary>
/// Spec 0.9 conformance (427 fixtures: valid 240, invalid 165,
/// unrepresentable 5, parseable-unrepresentable 4, strict-lossy 13).
/// Reuses the 0.8 runner cores against the 0.9 corpus and adds the
/// diagnostics-0.9 contract:
/// <list type="bullet">
/// <item>75 new invalid diagnostics (30 EOF + 3 escape + 42 malformed UTF-8) ship
/// <c>expected_location</c> metadata: <c>line</c>/<c>start</c> plus exactly
/// one of <c>end</c>/<c>minimum_end</c> — validated, never ignored.</item>
/// <item>Every invalid fixture is replayed through BOTH entry points
/// (string API and the raw-bytes API) and both backends where available,
/// so raw-byte invalid-UTF-8 coverage reaches every byte boundary.</item>
/// <item>When a fixture oracle carries <c>expected_location</c>, the
/// reported line number is a hard coordinate: <c>KtavException.Line</c>
/// must be an integer exactly equal to <c>expected_location.line</c>.
/// This check goes through ONE shared helper for every invalid-case
/// backend and entry point; the helper first validates the
/// <c>KtavErrorSpan</c> bounds (start, end/minimum_end) and only then
/// the exact line, so negative regressions prove the helper accepts a
/// correct span yet still rejects an off-by-one line. When
/// <c>expected_location</c> is absent, no line oracle is imposed and the
/// existing <c>AssertInvalidOracle</c> checks still apply.</item>
/// <item>Valid fixtures are additionally executed through the formatter
/// with its fixed-point property checked.</item>
/// </list>
/// </summary>
[TestFixture]
public class Spec09Conformance
{
    private static CorpusManifest Manifest() => TestPaths.Corpus09;

    private static string FixturePath(string category, CorpusFixture f) =>
        Path.Combine(TestPaths.Spec09, category, f.Path.Replace('/', Path.DirectorySeparatorChar));

    // ------------------------------------------------------------------
    // Guards
    // ------------------------------------------------------------------

    [Test]
    public void CorpusIsPresentWithPinnedCounts()
    {
        var manifest = Manifest();
        Assert.That(manifest.CategoriesByName.Keys,
            Is.EquivalentTo(CorpusManifest.PinnedCounts09.Keys));
        foreach (var (category, expected) in CorpusManifest.PinnedCounts09)
            Assert.That(manifest.CategoriesByName[category].Count, Is.EqualTo(expected),
                $"pinned count for {category}");
    }

    [Test]
    public void Diagnostics09ShipsExpectedLocationMetadata()
    {
        Manifest();
        int withLocation = 0;
        foreach (var f in Manifest().CategoriesByName["invalid"])
        {
            var oracle = Path.ChangeExtension(FixturePath("invalid", f), ".json");
            using var doc = JsonDocument.Parse(File.ReadAllText(oracle));
            if (doc.RootElement.TryGetProperty("expected_location", out _))
                withLocation++;
        }
        Assert.That(withLocation, Is.EqualTo(75),
            "the 0.9 diagnostics contract is 30 EOF + 3 escape + 42 malformed-UTF-8 fixtures with expected_location");
    }

    // ------------------------------------------------------------------
    // Case sources
    // ------------------------------------------------------------------

    private static IEnumerable<TestCaseData> Cases(string category)
    {
        Manifest();
        foreach (var f in Manifest().CategoriesByName[category])
        {
            var name = f.Path.Replace('\\', '/');
            yield return new TestCaseData(f).SetName($"{category}-09:{name}");
        }
    }

    public static IEnumerable<TestCaseData> ValidCases() => Cases("valid");
    public static IEnumerable<TestCaseData> InvalidCases() => Cases("invalid");
    public static IEnumerable<TestCaseData> UnrepresentableCases() => Cases("unrepresentable");
    public static IEnumerable<TestCaseData> ParseableUnrepresentableCases() => Cases("parseable-unrepresentable");
    public static IEnumerable<TestCaseData> StrictLossyCases() => Cases("strict-lossy");

    // ------------------------------------------------------------------
    // Runners
    // ------------------------------------------------------------------

    [TestCaseSource(nameof(ValidCases))]
    public void Valid(CorpusFixture fixture)
    {
        var ktavPath = FixturePath("valid", fixture);
        bool native = TestPaths.CabiBuilt();
        SpecConformance.ValidCore(ktavPath, native ? KtavBackend.Native : KtavBackend.Pure);
        SpecConformance.ValidCore(ktavPath, KtavBackend.Pure);

        // Formatter exercise (fixed point) on both backends.
        var src = File.ReadAllText(ktavPath);
        if (native)
        {
            string formatted = Ktav.Format(src, KtavBackend.Native);
            Assert.That(Ktav.Format(formatted, KtavBackend.Native), Is.EqualTo(formatted),
                $"format fixed point for {ktavPath}");
        }
        string formattedPure = Ktav.Format(src, KtavBackend.Pure);
        Assert.That(Ktav.Format(formattedPure, KtavBackend.Pure), Is.EqualTo(formattedPure),
            $"format fixed point (pure) for {ktavPath}");

        var canonicalPath = Path.ChangeExtension(ktavPath, ".canonical.ktav");
        if (File.Exists(canonicalPath))
            SpecConformance.ValidCanonicalCore(ktavPath, KtavBackend.Pure);
    }

    [TestCaseSource(nameof(InvalidCases))]
    public void Invalid(CorpusFixture fixture)
    {
        var ktavPath = FixturePath("invalid", fixture);
        var raw = File.ReadAllBytes(ktavPath);
        using var oracle = JsonDocument.Parse(File.ReadAllText(Path.ChangeExtension(ktavPath, ".json")));
        var expected = oracle.RootElement;

        if (fixture.Flags.Contains("raw_bytes"))
        {
            // Malformed UTF-8: only the byte API can see it; the raw UTF-8
            // bytes go to BOTH backends' file-bytes entry points.
            foreach (var backend in Backends())
            {
                var error = Assert.Throws<KtavException>(() => Ktav.LoadsUtf8(raw, backend),
                    $"expected invalid-UTF-8 rejection for {ktavPath} ({backend})")!;
                Assert.That(error.Error, Is.EqualTo("InvalidUtf8"), $"error class for {ktavPath}");
                Assert.That(error.SpecSection, Is.EqualTo("§6.15"), $"spec section for {ktavPath}");
                Assert.That(error.Span.HasValue, Is.True, $"UTF-8 error span missing for {ktavPath}");
                SpecConformance.AssertInvalidOracle(error, expected, ktavPath);
                AssertLineOracle(error.Line, error.Span, expected, ktavPath);
                AssertLocation(error, expected, ktavPath, invalidUtf8: true);
            }
            return;
        }

        Assert.That(TryDecodeStrictUtf8(raw, out var src), Is.True,
            $"malformed UTF-8 fixture missing raw_bytes flag: {ktavPath}");
        foreach (var backend in Backends())
        {
            // String entry point…
            var err1 = Assert.Throws<KtavException>(() => Ktav.Loads(src, backend),
                $"expected parse error for {ktavPath} ({backend})")!;
            SpecConformance.AssertInvalidOracle(err1, expected, ktavPath);
            AssertLineOracle(err1.Line, err1.Span, expected, ktavPath);
            AssertLocation(err1, expected, ktavPath, invalidUtf8: false);
            // …and the byte entry point on the same re-encoded bytes.
            var err2 = Assert.Throws<KtavException>(() => Ktav.LoadsUtf8(Encoding.UTF8.GetBytes(src), backend),
                $"expected parse error (bytes) for {ktavPath} ({backend})")!;
            SpecConformance.AssertInvalidOracle(err2, expected, ktavPath);
            AssertLineOracle(err2.Line, err2.Span, expected, ktavPath);
            AssertLocation(err2, expected, ktavPath, invalidUtf8: false);
        }
    }

    [TestCaseSource(nameof(UnrepresentableCases))]
    public void Unrepresentable(CorpusFixture fixture) =>
        SpecConformance.UnrepresentableCore(FixturePath("unrepresentable", fixture),
            TestPaths.CabiBuilt() ? KtavBackend.Native : KtavBackend.Pure);

    [TestCaseSource(nameof(ParseableUnrepresentableCases))]
    public void ParseableUnrepresentable(CorpusFixture fixture) =>
        SpecConformance.ParseableUnrepresentableCore(FixturePath("parseable-unrepresentable", fixture),
            TestPaths.CabiBuilt() ? KtavBackend.Native : KtavBackend.Pure);

    [TestCaseSource(nameof(StrictLossyCases))]
    public void StrictLossy(CorpusFixture fixture) =>
        SpecConformance.StrictLossyCore(FixturePath("strict-lossy", fixture),
            TestPaths.CabiBuilt() ? KtavBackend.Native : KtavBackend.Pure);

    // ------------------------------------------------------------------
    // Diagnostics-0.9 line-number contract: KtavException.Line
    // ------------------------------------------------------------------
    //
    // When a fixture oracle carries expected_location, its `line` field is
    // a hard coordinate: KtavException.Line must be an integer exactly
    // equal to it. NO message-string, schema-field or display-string
    // expectations are derived here — only the line coordinate. When
    // expected_location is absent, this helper imposes nothing and the
    // existing AssertInvalidOracle checks remain authoritative.

    /// <summary>
    /// Shared coordinate-oracle check used by EVERY invalid-case backend
    /// and entry point. Takes the actual line as <c>int?</c> and the
    /// actual span as <c>KtavErrorSpan?</c> (exactly what
    /// <c>KtavException</c> exposes) so negative regressions can
    /// exercise the helper directly without a real exception. When the
    /// oracle carries <c>expected_location</c>, the helper FIRST
    /// validates the span bounds (present, nonempty, start ==
    /// expected_location.start, end == expected_location.end or
    /// end >= expected_location.minimum_end) and ONLY THEN requires
    /// <c>actualLine</c> to be present and exactly equal to
    /// <c>expected_location.line</c>. When <c>expected_location</c> is
    /// absent, neither a span nor a line oracle is imposed.
    /// </summary>
    internal static void AssertLineOracle(int? actualLine, KtavErrorSpan? actualSpan, JsonElement expected, string path)
    {
        if (!expected.TryGetProperty("expected_location", out var loc))
            return; // no coordinate oracle: nothing to enforce here
        Assert.That(loc.TryGetProperty("start", out var startEl), Is.True,
            $"expected_location.start missing for {path}");
        long start = startEl.GetInt64();
        Assert.That(start, Is.GreaterThanOrEqualTo(0), $"expected_location.start for {path}");

        // Span bounds first: a correct range is a precondition for the
        // line comparison inside this very same helper.
        Assert.That(actualSpan.HasValue, Is.True, $"KtavErrorSpan must be present for {path}");
        var span = actualSpan!.Value;
        Assert.That(span.Start, Is.EqualTo(start), $"span.start for {path}");
        Assert.That(span.End, Is.GreaterThan(span.Start), $"span must be nonempty for {path}");
        bool hasEnd = loc.TryGetProperty("end", out var endEl);
        bool hasMinimumEnd = loc.TryGetProperty("minimum_end", out var minEndEl);
        Assert.That(hasEnd ^ hasMinimumEnd, Is.True,
            $"expected_location must carry exactly one of end/minimum_end for {path}");
        if (hasEnd)
            Assert.That(span.End, Is.EqualTo(endEl.GetInt64()), $"span.end for {path}");
        else
            Assert.That(span.End, Is.GreaterThanOrEqualTo(minEndEl.GetInt64()),
                $"span.end must reach minimum_end for {path}");

        // Then the exact line coordinate.
        Assert.That(loc.TryGetProperty("line", out var lineEl), Is.True,
            $"expected_location.line missing for {path}");
        Assert.That(lineEl.ValueKind, Is.EqualTo(JsonValueKind.Number),
            $"expected_location.line type for {path}");
        int expectedLine = lineEl.GetInt32();
        Assert.That(expectedLine, Is.GreaterThanOrEqualTo(1),
            $"expected_location.line must be 1-based for {path}");
        Assert.That(actualLine.HasValue, Is.True,
            $"KtavException.Line must be present for {path}");
        Assert.That(actualLine!.Value, Is.EqualTo(expectedLine),
            $"KtavException.Line must exactly equal expected_location.line for {path}");
    }

    private static void ExpectFailure(Action act, string because)
    {
        Assert.That(() => act(), Throws.TypeOf<AssertionException>(), because);
    }

    private const string LineSevenOracle =
        "{\"expected_error\":\"UnclosedCompound\",\"expected_location\":{\"line\":7,\"start\":0,\"end\":1}}";

    [Test]
    public void LineOracleAcceptsExactMatchWithValidSpan()
    {
        using var oracleDoc = JsonDocument.Parse(LineSevenOracle);
        // Valid span (0,1) plus exact line 7: accepted by the helper.
        Assert.That(
            () => AssertLineOracle(7, new KtavErrorSpan(0, 1), oracleDoc.RootElement, "synthetic"),
            Throws.Nothing,
            "a valid span and an exact line match must be accepted by the shared helper");
    }

    [Test]
    public void LineOracleRejectsOffByOneLineDespiteValidSpan()
    {
        // Negative regression: the SAME valid KtavErrorSpan(0,1) passes
        // the span-bounds validation inside the helper, and the line
        // comparator then rejects actual = expected + 1.
        using var oracleDoc = JsonDocument.Parse(LineSevenOracle);
        ExpectFailure(
            () => AssertLineOracle(8, new KtavErrorSpan(0, 1), oracleDoc.RootElement, "synthetic"),
            "an off-by-one line (actual = expected + 1) with a correct error span must be rejected");
    }

    [Test]
    public void LineOracleRejectsMissingLineWhenOraclePinsOne()
    {
        using var oracleDoc = JsonDocument.Parse(LineSevenOracle);
        ExpectFailure(
            () => AssertLineOracle(null, new KtavErrorSpan(0, 1), oracleDoc.RootElement, "synthetic"),
            "a missing KtavException.Line against a pinned expected_location.line must be rejected");
    }

    [Test]
    public void LineOracleRejectsMissingOrWrongSpanBeforeLineCheck()
    {
        using var oracleDoc = JsonDocument.Parse(LineSevenOracle);
        ExpectFailure(
            () => AssertLineOracle(7, null, oracleDoc.RootElement, "synthetic"),
            "a missing KtavErrorSpan against a pinned expected_location must be rejected");
        ExpectFailure(
            () => AssertLineOracle(7, new KtavErrorSpan(5, 9), oracleDoc.RootElement, "synthetic"),
            "a wrong span start must be rejected before the line comparison");
    }

    [Test]
    public void LineOracleRejectsZeroOrNegativeOracleLine()
    {
        // Line coordinates are 1-based: an oracle pinning line 0 is
        // itself invalid and must be rejected.
        using var zero = JsonDocument.Parse(
            "{\"expected_error\":\"UnclosedCompound\",\"expected_location\":{\"line\":0,\"start\":0,\"end\":1}}");
        ExpectFailure(
            () => AssertLineOracle(0, new KtavErrorSpan(0, 1), zero.RootElement, "synthetic"),
            "a 0-based oracle line violates the 1-based contract and must be rejected");
    }

    [Test]
    public void LineOracleImposesNothingWithoutExpectedLocation()
    {
        using var oracleDoc = JsonDocument.Parse(
            "{\"expected_error\":\"DuplicateKey\"}");
        Assert.That(
            () => AssertLineOracle(null, null, oracleDoc.RootElement, "synthetic"),
            Throws.Nothing,
            "no coordinate oracle is imposed when expected_location is absent");
        Assert.That(
            () => AssertLineOracle(123, new KtavErrorSpan(9, 10), oracleDoc.RootElement, "synthetic"),
            Throws.Nothing,
            "no coordinate oracle is imposed when expected_location is absent");
    }

    // ------------------------------------------------------------------
    // expected_location validation (line/start + exactly one end/minimum_end)
    // ------------------------------------------------------------------

    internal static void AssertLocation(KtavException error, JsonElement expected, string path, bool invalidUtf8)
    {
        if (!expected.TryGetProperty("expected_location", out var loc))
        {
            Assert.That(expected.TryGetProperty("expected_error", out _), Is.True,
                $"expected_error missing for {path}");
            return;
        }
        Assert.That(loc.ValueKind, Is.EqualTo(JsonValueKind.Object), $"expected_location type for {path}");

        // Span bounds AND the exact line: the same shared helper used
        // everywhere (single source of truth for the coordinate oracle).
        AssertLineOracle(error.Line, error.Span, expected, path);

        // Invalid UTF-8 never reports line text (no replacement-char
        // decoding of bytes that are not valid source).
        if (invalidUtf8)
            Assert.That(error.LineText, Is.Null, $"line_text must be null for invalid UTF-8: {path}");
    }

    private static IEnumerable<KtavBackend> Backends()
    {
        // The pure backend ALWAYS runs every fixture (no skips in the
        // pure-backend CI job); the native backend joins whenever a cabi
        // binary exists (full test job).
        if (TestPaths.CabiBuilt()) yield return KtavBackend.Native;
        yield return KtavBackend.Pure;
    }

    private static bool TryDecodeStrictUtf8(byte[] bytes, out string text)
    {
        try
        {
            text = new UTF8Encoding(false, true).GetString(bytes);
            return true;
        }
        catch (DecoderFallbackException)
        {
            text = string.Empty;
            return false;
        }
    }
}
