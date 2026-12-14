"""CI regressions for ci/check_nuget_published.py: equality, mismatch,
not-found, error and the conservative fail-closed signed-package policy
(injected fetch; no network access, no absolute paths).

Signed-package policy under test: NO real signed `.nupkg` exists in this
tree, so the repository-signature format/identity is UNVERIFIED. The
synthetic positive test that once accepted a placeholder-MIME signed
package as identity-equal has been REMOVED — it proved only a synthetic
shape, not NuGet.org compatibility. Any non-byte-identical container
pair where either side carries `.signature.p7s` must fail closed until
a real signed/unsigned pair is obtained and reviewed; the accepted
signed format must not be invented here."""

import importlib.util
import io
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path

spec = importlib.util.spec_from_file_location('check_nuget_published', Path(__file__).resolve().parents[1] / 'ci/check_nuget_published.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

def zip_bytes(entries):
    """Build a ZIP container from an ordered (name, bytes) list. Names
    must be unique here — duplicate-member cases are built directly with
    zipfile.ZipFile in the specific tests that need them."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        for name, data in entries:
            archive.writestr(name, data)
    return buffer.getvalue()


# A minimal but STRUCTURALLY CORRECT NuGet package fixture: OPC
# [Content_Types].xml, the package-level _rels/.rels relationship
# pointing at the .nuspec, valid nuspec metadata (id/version), and the
# managed payload. The helper only compares ZIP members byte-for-byte,
# but the fixture must still be a well-formed package, not arbitrary
# bytes.
CONTENT_TYPES_XML = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
    '  <Default Extension="rels" '
    'ContentType="application/vnd.openxmlformats-package.relationships+xml" />\n'
    '  <Default Extension="xml" ContentType="application/xml" />\n'
    '  <Default Extension="dll" ContentType="application/octet-stream" />\n'
    '  <Override PartName="/Ktav.nuspec" '
    'ContentType="application/vnd.nuget.nuspec+xml" />\n'
    '</Types>\n').encode('utf-8')

RELS_XML = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<Relationships '
    'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
    '  <Relationship Id="R1" '
    'Type="http://schemas.microsoft.com/packaging/2010/07/manifest" '
    'Target="/Ktav.nuspec" />\n'
    '</Relationships>\n').encode('utf-8')

NUSPEC_XML = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<package xmlns="http://schemas.microsoft.com/packaging/2013/05/nuspec.xsd">\n'
    '  <metadata>\n'
    '    <id>Ktav</id>\n'
    '    <version>0.9.0</version>\n'
    '    <authors>Ktav contributors</authors>\n'
    '  </metadata>\n'
    '</package>\n').encode('utf-8')

CANDIDATE_ENTRIES = [
    ('[Content_Types].xml', CONTENT_TYPES_XML),
    ('_rels/.rels', RELS_XML),
    ('Ktav.nuspec', NUSPEC_XML),
    ('lib/net8.0/Ktav.dll', b'managed'),
]

# The candidate fixture MUST be a structurally valid ZIP .nupkg: the
# helper always parses both sides as ZIP members BEFORE any byte
# equality shortcut, so plain non-ZIP bytes are rejected even when the
# published body is byte-identical (that rejection is its own negative
# test below).
CANDIDATE = zip_bytes(CANDIDATE_ENTRIES)
OTHER = b'a-different-package'
URL = module.FLAT_CONTAINER_TEMPLATE.format(lower_id='ktav', version='0.9.0')


class CheckNugetPublishedTest(unittest.TestCase):
    def probe(self, fetch_fn, candidate=CANDIDATE):
        return module.probe(fetch_fn, candidate, 'Ktav', '0.9.0')

    def test_exact_url_is_queried(self):
        seen = []

        def fetch(url):
            seen.append(url)
            return 404, None

        self.probe(fetch)
        self.assertEqual(seen, [URL])

    def test_not_found_allows_publication(self):
        verdict = self.probe(lambda url: (404, None))
        self.assertEqual(verdict, 'not-published')

    def test_identical_published_bytes_are_accepted(self):
        # POSITIVE (content-based): valid ZIP candidate, byte-identical
        # unsigned published container is identity-equal — no bytes are
        # changed, so no signature question even arises.
        verdict = self.probe(lambda url: (200, CANDIDATE), candidate=CANDIDATE)
        self.assertEqual(verdict, 'identical')

    def test_altered_payload_member_fails_closed_byte_by_byte(self):
        # POSITIVE/NEGATIVE pair (content-based, unsigned): a recompressed
        # container whose members are all byte-identical but whose bytes
        # differ is NOT accepted, and any altered payload member byte is
        # caught by direct byte comparison — no hash is involved.
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        recompressed = zip_bytes(list(reversed(CANDIDATE_ENTRIES)))
        self.assertNotEqual(candidate, recompressed)
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, recompressed), candidate=candidate)
        self.assertIn('without a repository signature', str(context.exception))

        tampered = [(name, data + b'X') if name == 'lib/net8.0/Ktav.dll' else (name, data)
                    for name, data in CANDIDATE_ENTRIES]
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, zip_bytes(tampered)), candidate=candidate)
        self.assertIn('members differ', str(context.exception))

    def test_identical_non_zip_bytes_fail_closed(self):
        # Even byte-identical non-ZIP bytes are rejected: the helper
        # parses both sides as ZIP containers first (fail-closed).
        raw = b'not-a-zip-at-all'
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, raw), candidate=raw)
        self.assertIn('not a readable ZIP container', str(context.exception))

    # ---- conservative signed-package policy: FAIL CLOSED ----

    def signed_published_entries(self, content_types_xml):
        """A SYNTHETIC repository-signed shape used ONLY for negative
        tests: candidate payload members with an arbitrary (fictitious)
        Content-Type declaration for the .signature.p7s part and the
        appended signature member. No MIME label is claimed to be real —
        the helper must reject this entire class without inspecting it."""
        updated = content_types_xml.replace(
            b'</Types>',
            b'  <Override PartName="/.signature.p7s" '
            b'ContentType="application/pkcs7-signature-placeholder" />\n'
            b'</Types>\n')
        assert updated != content_types_xml
        entries = [(name, updated if name == '[Content_Types].xml' else data)
                   for name, data in CANDIDATE_ENTRIES]
        return entries + [(module.SIGNATURE_MEMBER, b'signature-blob')]

    def test_signed_package_with_placeholder_content_type_fails_closed(self):
        # NEGATIVE regression replacing the removed synthetic positive
        # test: a published container that differs from the candidate and
        # carries `.signature.p7s` with a fictitious/any Content-Type
        # must fail closed — the signed NuGet format is unverified
        # against a real signed/unsigned pair, so nothing may be
        # normalized, guessed or accepted here.
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        candidate_types = dict(CANDIDATE_ENTRIES)['[Content_Types].xml']
        published = zip_bytes(self.signed_published_entries(candidate_types))
        self.assertNotEqual(candidate, published)  # container bytes really differ
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, published), candidate=candidate)
        self.assertIn('signed NuGet format/identity cannot be accepted',
                      str(context.exception))
        self.assertIn('real signed/unsigned package pair', str(context.exception))

    def test_bare_signature_member_without_content_types_change_fails_closed(self):
        # A bare .signature.p7s member with an UNCHANGED map: same
        # fail-closed signed-package policy.
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        published = zip_bytes(CANDIDATE_ENTRIES + [(module.SIGNATURE_MEMBER, b'signature-blob')])
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, published), candidate=candidate)
        self.assertIn('signed NuGet format/identity cannot be accepted',
                      str(context.exception))

    def test_signature_member_on_candidate_side_with_differing_container_fails_closed(self):
        # If the CANDIDATE itself carries a signature member and the
        # published container differs byte-wise, the same fail-closed
        # policy applies — the format is unverified either way.
        candidate = zip_bytes(CANDIDATE_ENTRIES + [(module.SIGNATURE_MEMBER, b'sig')])
        published = zip_bytes(CANDIDATE_ENTRIES + [(module.SIGNATURE_MEMBER, b'other-sig')])
        self.assertNotEqual(candidate, published)
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, published), candidate=candidate)
        self.assertIn('signed NuGet format/identity cannot be accepted',
                      str(context.exception))

    def test_signed_package_changing_payload_fails_closed(self):
        # Even if the signature-bearing shape also tampers a payload
        # member, the signed-format preflight still refuses the replay —
        # no path exists that accepts a differing signed container.
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        candidate_types = dict(CANDIDATE_ENTRIES)['[Content_Types].xml']
        entries = self.signed_published_entries(candidate_types)
        tampered = [(name, data + b'X') if name == 'lib/net8.0/Ktav.dll' else (name, data)
                    for name, data in entries]
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, zip_bytes(tampered)), candidate=candidate)
        self.assertIn('signed NuGet format/identity cannot be accepted',
                      str(context.exception))

    def test_extra_unexpected_member_fails_closed(self):
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        published = zip_bytes(CANDIDATE_ENTRIES + [('something-else.bin', b'x')])
        with self.assertRaises(SystemExit):
            self.probe(lambda url: (200, published), candidate=candidate)

    def test_missing_member_fails_closed(self):
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        published = zip_bytes(CANDIDATE_ENTRIES[:-1])
        with self.assertRaises(SystemExit):
            self.probe(lambda url: (200, published), candidate=candidate)

    def test_duplicate_zip_members_fail_closed(self):
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            for name, data in CANDIDATE_ENTRIES:
                archive.writestr(name, data)
            archive.writestr('Ktav.nuspec', b'duplicate member')  # same name twice
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, buffer.getvalue()), candidate=candidate)
        self.assertIn('duplicate ZIP member', str(context.exception))

    def test_differing_published_bytes_fail_closed(self):
        # Non-ZIP body with the same size shape: member comparison must
        # fail closed on the unreadable container.
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, OTHER))
        self.assertIn('not a readable ZIP container', str(context.exception))

    def test_unexplained_container_change_without_signature_fails_closed(self):
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        # Same members with identical bytes, but a different container
        # (different member order / recompression) and no signature member:
        # the container changed for an unexplained reason — fail closed.
        published = zip_bytes(list(reversed(CANDIDATE_ENTRIES)))
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, published), candidate=candidate)
        self.assertIn('without a repository signature', str(context.exception))

    def test_unexpected_http_status_fails_closed(self):
        for status in (301, 403, 500, 503):
            with self.assertRaises(SystemExit):
                self.probe(lambda url, status=status: (status, None))

    def test_http_200_with_missing_body_fails_closed(self):
        with self.assertRaises(SystemExit):
            self.probe(lambda url: (200, None))

    def test_network_failure_fails_closed(self):
        # Both an injected fetch that raises and one that reports
        # status None must fail closed.
        def explode(url):
            raise OSError('connection reset')

        with self.assertRaises(SystemExit):
            self.probe(explode)
        with self.assertRaises(SystemExit):
            self.probe(lambda url: (None, None))

    def test_redirects_are_never_followed(self):
        # Handler-level: the redirect policy must refuse to build a
        # redirect request (this is what makes urlopen surface the
        # original 3xx as HTTPError).
        for code in (301, 302, 307, 308):
            result = module._NoRedirect().redirect_request(
                req=None, fp=None, code=code, msg='moved', headers=None, newurl='https://elsewhere/example')
            self.assertIsNone(result)

        # Fetch-level, still without network: a stub opener raising the
        # HTTPError that urlopen would produce for a refused redirect
        # must make fetch() report the original 3xx status.
        import email.message

        class _StubRedirectOpener:
            def open(self, request, timeout=None):
                headers = email.message.Message()
                headers['Location'] = 'https://elsewhere/example'
                raise urllib.error.HTTPError(
                    request.full_url, 301, 'Moved Permanently', headers, io.BytesIO(b''))

        original_opener = module._OPENER
        module._OPENER = _StubRedirectOpener()
        try:
            status, body = module.fetch(URL)
        finally:
            module._OPENER = original_opener
        self.assertEqual((status, body), (301, None))

        # End to end through probe(): a redirect status must fail closed.
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (301, None))
        self.assertIn('unexpected HTTP status 301', str(context.exception))

    def test_main_requires_exactly_three_arguments(self):
        self.assertEqual(module.main(['check_nuget_published.py']), 2)
        self.assertEqual(
            module.main(['check_nuget_published.py', 'a', 'b', 'c', 'd']), 2)

    def test_main_missing_candidate_returns_two(self):
        with tempfile.TemporaryDirectory() as directory:
            absent = Path(directory) / 'definitely-absent.nupkg'
            self.assertEqual(
                module.main(['check_nuget_published.py', str(absent), 'Ktav', '0.9.0']), 2)

    def test_main_exit_code_zero_for_both_successful_verdicts(self):
        # Exit code 0 for not-published...
        seen_codes = []

        original_fetch = module.fetch
        module.fetch = lambda url: (404, None)
        try:
            with tempfile.TemporaryDirectory() as directory:
                candidate = Path(directory) / 'Ktav.0.9.0.nupkg'
                candidate.write_bytes(CANDIDATE)
                seen_codes.append(module.main(
                    ['check_nuget_published.py', str(candidate), 'Ktav', '0.9.0']))
        finally:
            module.fetch = original_fetch
        self.assertEqual(seen_codes, [0])

        # ...and 0 for byte-identical (unsigned) published package. The
        # synthetic signed positive case is deliberately absent: no
        # accepted signed format exists until a real pair is reviewed.
        module.fetch = lambda url: (200, CANDIDATE)
        try:
            with tempfile.TemporaryDirectory() as directory:
                candidate = zip_bytes(CANDIDATE_ENTRIES)
                package = Path(directory) / 'Ktav.0.9.0.nupkg'
                package.write_bytes(candidate)
                seen_codes.append(module.main(
                    ['check_nuget_published.py', str(package), 'Ktav', '0.9.0']))
        finally:
            module.fetch = original_fetch
        self.assertEqual(seen_codes[1], 0)
        self.assertEqual(len(seen_codes), 2)


if __name__ == '__main__':
    unittest.main()
