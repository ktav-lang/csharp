using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using NUnit.Framework;

namespace Ktav.Tests;

[TestFixture]
public class Portable09Tests
{
    private const KtavBackend Pure = KtavBackend.Pure;

    [Test]
    public void PortableCases()
    {
        var file = Environment.GetEnvironmentVariable("KTAV_PORTABLE");
        if (file == null) return; // Generated in the no-native job.
        using var doc = JsonDocument.Parse(File.ReadAllBytes(file));
        Assert.That(doc.RootElement.GetArrayLength(), Is.EqualTo(1577));
        int i = 0;
        var failures = new System.Collections.Generic.List<string>();
        foreach (var row in doc.RootElement.EnumerateArray())
        {
            try { Run(row); }
            catch (Exception ex) { failures.Add($"case {i}: {row}: {ex.Message}"); }
            i++;
        }
        if (failures.Count != 0) Assert.Fail(string.Join(Environment.NewLine, failures));
    }

    private static void Run(JsonElement row)
    {
        string op = row[0].GetString()!, src = row[1].GetString()!, path = row[2].GetString()!;
        var arg = op == "utf8" ? KtavNull.Instance : WireJson.Decode(Encoding.UTF8.GetBytes(row[3].GetString()!));
        string want = row[4].GetString()!;
        var keys = row[5].EnumerateArray().Select(x => x.GetString()!).ToArray();
        switch (op)
        {
            case "edit":
                Assert.That(Ktav.EditValue(src, path, arg, Pure), Is.EqualTo(want));
                Assert.That(Ktav.EditValueSegments(src, keys, arg, Pure), Is.EqualTo(want));
                break;
            case "insert":
                Assert.That(Ktav.InsertValue(src, path, arg, Pure), Is.EqualTo(want));
                Assert.That(Ktav.InsertValueSegments(src, keys, arg, Pure), Is.EqualTo(want));
                break;
            case "remove":
                Assert.That(Ktav.RemoveValue(src, path, Pure), Is.EqualTo(want));
                Assert.That(Ktav.RemoveValueSegments(src, keys, Pure), Is.EqualTo(want));
                break;
            case "rename":
                var key = ((KtavString)arg).Value;
                Assert.That(Ktav.RenameKey(src, path, key, Pure), Is.EqualTo(want));
                Assert.That(Ktav.RenameKeySegments(src, keys, key, Pure), Is.EqualTo(want));
                break;
            case "transition":
            case "expand":
                var got = Ktav.EditValue(src, path, arg, Pure);
                Assert.That(WireJson.Encode(Ktav.Loads(got, Pure)),
                    Is.EqualTo(WireJson.Encode(Ktav.Loads(want, Pure))));
                if (op == "expand") Assert.That(got, Does.Contain("cfg: {\n"));
                else
                {
                    Assert.That(got, Does.StartWith(keys[0]).And.EndWith(keys[1]));
                    if (src == want) Assert.That(got, Is.EqualTo(src));
                }
                break;
            case "unsupported":
                var unsupported = Assert.Throws<KtavException>(() => Ktav.EditValue(src, path, arg, Pure))!;
                Assert.That(unsupported.Error, Is.EqualTo("EditUnsupported"));
                break;
            case "escape":
                var error = Assert.Throws<KtavException>(() => Ktav.Loads(src, Pure))!;
                Assert.That(error.Error, Is.EqualTo("BadEscapeSequence"));
                Assert.That(error.Span?.Start, Is.EqualTo(long.Parse(path)));
                Assert.That(error.Span?.End, Is.EqualTo(long.Parse(want)));
                break;
            case "writer":
                foreach (var write in new Func<KtavValue, KtavBackend, string>[]
                         { Ktav.Dumps, Ktav.DumpsForceStrings, Ktav.EmitCanonical })
                {
                    var writer = Assert.Throws<KtavException>(() => write(arg, Pure))!;
                    Assert.That(writer.Reason, Is.EqualTo(path));
                    Assert.That(writer.Path, Is.EqualTo(keys));
                }
                break;
            case "format":
                Assert.That(Ktav.Format(src, Pure), Is.EqualTo(want));
                break;
            case "trivia":
                Assert.That(Ktav.Format(src, Pure) != Ktav.CanonicalFromSource(src, Pure), Is.EqualTo(want == "true"));
                break;
            case "utf8":
                using (var raw = JsonDocument.Parse(row[3].GetString()!))
                {
                    var input = raw.RootElement.EnumerateArray().Select(x => x.GetByte()).ToArray();
                    var utf8 = Assert.Throws<KtavException>(() => Ktav.LoadsUtf8(input, Pure))!;
                    Assert.That(utf8.Error, Is.EqualTo("InvalidUtf8"));
                }
                break;
            case "invalid":
                Assert.Throws<KtavException>(() => Ktav.Loads(src, Pure));
                break;
            case "value":
                Assert.That(WireJson.Encode(Ktav.Loads(src, Pure)), Is.EqualTo(WireJson.Encode(arg)));
                break;
            case "document":
            case "roundtrip":
                var value = op == "document" ? Ktav.Loads(src, Pure) : arg;
                var restored = Ktav.Loads(Ktav.Dumps(value, Pure), Pure);
                Assert.That(WireJson.Encode(restored), Is.EqualTo(WireJson.Encode(value)));
                break;
            default: Assert.Fail(op); break;
        }
    }
}
