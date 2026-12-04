"""CI regressions for ci/check_nuget_published.py: equality, mismatch,
not-found, error and repository-signature flows (injected fetch; no
network access, no absolute paths)."""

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
        # Valid ZIP candidate, byte-identical published container.
        verdict = self.probe(lambda url: (200, CANDIDATE), candidate=CANDIDATE)
        self.assertEqual(verdict, 'identical')

    def test_identical_non_zip_bytes_fail_closed(self):
        # Even byte-identical non-ZIP bytes are rejected: the helper
        # parses both sides as ZIP containers first (fail-closed).
        raw = b'not-a-zip-at-all'
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, raw), candidate=raw)
        self.assertIn('not a readable ZIP container', str(context.exception))

    @staticmethod
    def signed_published_entries(content_types_xml):
        """A realistic repository-signed package: the candidate payload
        members byte-for-byte, the [Content_Types].xml updated with the
        OPC declaration for the new .signature.p7s part, and the
        appended signature member. The declared ContentType value is a
        LOCAL PLACEHOLDER: the exact MIME label NuGet writes cannot be
        confirmed from offline knowledge, so neither this test nor the
        helper pins it — the helper enforces the structural shape (only
        the signature declaration added, everything else unchanged)."""
        updated = content_types_xml.replace(
            b'</Types>',
            b'  <Override PartName="/.signature.p7s" '
            b'ContentType="application/pkcs7-signature-placeholder" />\n'
            b'</Types>\n')
        assert updated != content_types_xml
        entries = [(name, updated if name == '[Content_Types].xml' else data)
                   for name, data in CANDIDATE_ENTRIES]
        return entries + [(module.SIGNATURE_MEMBER, b'signature-blob')]

    def test_repository_signed_published_package_is_identity_equal(self):
        # SCOPE LIMITATION (reported, not a NuGet.org compatibility
        # claim): no verifiably signed real package specimen exists in
        # this offline tree, so this positive case proves ONLY that the
        # STRUCTURAL rule (payload byte-equality + exactly one appended
        # signature member + exactly one signature content-type
        # declaration, nothing else changed) accepts the canonical
        # signed shape built here with a LOCAL placeholder MIME label.
        # It does NOT prove acceptance of a real NuGet.org-signed
        # package. The negative cases below still fail closed on any
        # partial table difference on EITHER the Default or the
        # Override side.
        #
        # NuGet.org appends an OPC repository signature (.signature.p7s)
        # and must declare the new part in the OPC content-type map;
        # container bytes differ, every payload member byte does not.
        # Under the structural rule this must be treated as
        # identity-equal (structure-level acceptance only).
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        candidate_types = dict(CANDIDATE_ENTRIES)['[Content_Types].xml']
        published = zip_bytes(self.signed_published_entries(candidate_types))
        self.assertNotEqual(candidate, published)  # container bytes really differ
        verdict = self.probe(lambda url: (200, published), candidate=candidate)
        self.assertEqual(verdict, 'identical')

    def test_signed_package_changing_payload_and_not_just_signature_metadata_fails_closed(self):
        # A changed payload member next to the signature part: byte
        # comparison must catch it — no hash may mask the difference.
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        candidate_types = dict(CANDIDATE_ENTRIES)['[Content_Types].xml']
        entries = self.signed_published_entries(candidate_types)
        tampered = [(name, data + b'X') if name == 'lib/net8.0/Ktav.dll' else (name, data)
                    for name, data in entries]
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, zip_bytes(tampered)), candidate=candidate)
        # The signature member is still the only extra member, so the
        # signed branch reports the non-signature shared-member
        # difference; the generic 'members differ' verdict only applies
        # to packages without the signature part.
        self.assertIn('without exactly the required', str(context.exception))

    def test_signed_package_with_non_signature_content_type_change_fails_closed(self):
        # The content-type map may only gain the signature declaration;
        # any other addition/change is fail-closed.
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        candidate_types = dict(CANDIDATE_ENTRIES)['[Content_Types].xml']
        entries = self.signed_published_entries(candidate_types)
        unrelated = [(name,
                      data.replace(
                          b'PartName="/.signature.p7s"', b'PartName="/unrelated.xml"')
                      if name == '[Content_Types].xml' else data)
                     for name, data in entries]
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, zip_bytes(unrelated)), candidate=candidate)
        self.assertIn('not exactly one signature content-type declaration', str(context.exception))

    def test_signature_override_declared_before_existing_overrides_is_accepted(self):
        # Deterministic ordering-independent POSITIVE case: the signature
        # Override declaration appearing BEFORE the pre-existing Override
        # elements in [Content_Types].xml is the same structural change
        # as the appended one — the acceptance rule must not depend on
        # ZIP/XML declaration order.
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        candidate_types = dict(CANDIDATE_ENTRIES)['[Content_Types].xml']
        reordered = candidate_types.replace(
            b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n',
            b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
            b'  <Override PartName="/.signature.p7s" '
            b'ContentType="application/pkcs7-signature-placeholder" />\n')
        assert reordered != candidate_types
        entries = [(name, reordered if name == '[Content_Types].xml' else data)
                   for name, data in CANDIDATE_ENTRIES]
        published = zip_bytes(entries + [(module.SIGNATURE_MEMBER, b'signature-blob')])
        verdict = self.probe(lambda url: (200, published), candidate=candidate)
        self.assertEqual(verdict, 'identical')

    def test_forged_override_alongside_signature_in_any_order_fails_closed(self):
        # A forged unrelated Override appended AFTER the genuine
        # signature Override: two new Override declarations must fail
        # closed regardless of declaration order (the pre-ordering
        # positive case above is the inverse).
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        candidate_types = dict(CANDIDATE_ENTRIES)['[Content_Types].xml']
        forged_after = candidate_types.replace(
            b'</Types>',
            b'  <Override PartName="/.signature.p7s" '
            b'ContentType="application/pkcs7-signature-placeholder" />\n'
            b'  <Override PartName="/forged.xml" ContentType="application/xml" />\n'
            b'</Types>\n')
        assert forged_after != candidate_types
        entries = [(name, forged_after if name == '[Content_Types].xml' else data)
                   for name, data in CANDIDATE_ENTRIES]
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, zip_bytes(entries + [(module.SIGNATURE_MEMBER, b'signature-blob')])), candidate=candidate)
        self.assertIn('not exactly one signature content-type declaration', str(context.exception))

    def test_signature_default_and_override_added_together_fail_closed(self):
        # BOTH tables gain a signature-looking declaration at once
        # (Default Extension="p7s" AND Override /.signature.p7s): the
        # exactly-one-table rule must reject this regardless of the fact
        # that each declaration individually looks like the genuine
        # signature declaration.
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        candidate_types = dict(CANDIDATE_ENTRIES)['[Content_Types].xml']
        both = candidate_types.replace(
            b'</Types>',
            b'  <Default Extension="p7s" '
            b'ContentType="application/pkcs7-signature-placeholder" />\n'
            b'  <Override PartName="/.signature.p7s" '
            b'ContentType="application/pkcs7-signature-placeholder" />\n'
            b'</Types>\n')
        assert both != candidate_types
        entries = [(name, both if name == '[Content_Types].xml' else data)
                   for name, data in CANDIDATE_ENTRIES]
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, zip_bytes(entries + [(module.SIGNATURE_MEMBER, b'signature-blob')])), candidate=candidate)
        self.assertIn('not exactly one signature content-type declaration', str(context.exception))

    def test_bare_signature_member_without_content_types_change_fails_closed(self):
        # Regression: a bare .signature.p7s member with an UNCHANGED
        # [Content_Types].xml must fail closed even though every payload
        # byte is identical — real repository signing always declares
        # the signature part in the OPC map, so this shape is not
        # produced by genuine signing.
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        published = zip_bytes(CANDIDATE_ENTRIES + [(module.SIGNATURE_MEMBER, b'signature-blob')])
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, published), candidate=candidate)
        self.assertIn('without exactly the required', str(context.exception))

    def test_signed_package_with_map_edited_without_signature_declaration_fails_closed(self):
        # The map WAS changed next to the signature part, but the change
        # is NOT the signature declaration (here: an unrelated removal):
        # fail closed — distinct from the bare-signature case above.
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        edited = [(name,
                   data.replace(
                       b'<Default Extension="dll" ContentType="application/octet-stream" />\n',
                       b'') if name == '[Content_Types].xml' else data)
                  for name, data in CANDIDATE_ENTRIES]
        assert edited != CANDIDATE_ENTRIES
        entries = edited + [(module.SIGNATURE_MEMBER, b'signature-blob')]
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, zip_bytes(entries)), candidate=candidate)
        self.assertIn('not exactly one signature content-type declaration', str(context.exception))

    def test_signed_package_with_changed_root_attribute_fails_closed(self):
        # A new root attribute on the published [Content_Types].xml next
        # to the signature declaration is an unexplained change: real
        # signing never needs to add root attributes — fail closed even
        # though the declaration diff itself would be fine.
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        candidate_types = dict(CANDIDATE_ENTRIES)['[Content_Types].xml']
        entries = self.signed_published_entries(candidate_types)
        rooted = [(name,
                   data.replace(
                       b'<Types xmlns=',
                       b'<Types evil:stamp="1" xmlns:evil="http://example.invalid" xmlns=')
                   if name == '[Content_Types].xml' else data)
                  for name, data in entries]
        assert rooted != entries
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, zip_bytes(rooted)), candidate=candidate)
        self.assertIn('root attributes changed', str(context.exception))

    def test_signed_package_with_nested_or_text_content_fails_closed(self):
        # Nested child elements inside a declaration and non-whitespace
        # text are data, not formatting: both must fail closed.
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        candidate_types = dict(CANDIDATE_ENTRIES)['[Content_Types].xml']
        entries = self.signed_published_entries(candidate_types)

        nested = [(name,
                   data.replace(
                       b'ContentType="application/pkcs7-signature-placeholder" />',
                       b'ContentType="application/pkcs7-signature-placeholder">'
                       b'<inner x="1" /></Override>')
                   if name == '[Content_Types].xml' else data)
                  for name, data in entries]
        assert nested != entries
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, zip_bytes(nested)), candidate=candidate)
        self.assertIn('nested child element', str(context.exception))

        texty = [(name,
                  data.replace(
                      b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
                      b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">smuggled')
                  if name == '[Content_Types].xml' else data)
                 for name, data in entries]
        assert texty != entries
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, zip_bytes(texty)), candidate=candidate)
        self.assertIn('non-whitespace text', str(context.exception))

    def test_content_types_with_foreign_namespace_child_fails_closed(self):
        # Children are matched by FULL QName: a foreign-namespace element
        # mimicking an Override (e.g. `<evil:Override …>`) is not an OPC
        # declaration and must fail closed, not be accepted as the
        # signature declaration.
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        candidate_types = dict(CANDIDATE_ENTRIES)['[Content_Types].xml']
        entries = self.signed_published_entries(candidate_types)
        foreign = [(name,
                    data.replace(
                        b'<Override PartName="/.signature.p7s"',
                        b'<evil:Override PartName="/.signature.p7s" xmlns:evil="http://example.invalid"')
                    if name == '[Content_Types].xml' else data)
                    for name, data in entries]
        assert foreign != entries
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, zip_bytes(foreign)), candidate=candidate)
        self.assertIn('unexpected [Content_Types].xml child element', str(context.exception))

    def test_content_types_with_extra_attribute_fails_closed(self):
        # Every OPC declaration must carry EXACTLY its unqualified OPC
        # attribute set; an extra attribute must fail closed rather than
        # widen the map unnoticed.
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        candidate_types = dict(CANDIDATE_ENTRIES)['[Content_Types].xml']
        entries = self.signed_published_entries(candidate_types)
        extra_attr = [(name,
                       data.replace(
                           b'PartName="/.signature.p7s"',
                           b'PartName="/.signature.p7s" evil:flag="1" xmlns:evil="http://example.invalid"')
                       if name == '[Content_Types].xml' else data)
                      for name, data in entries]
        assert extra_attr != entries
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, zip_bytes(extra_attr)), candidate=candidate)
        self.assertIn('unexpected attributes', str(context.exception))

    def test_content_types_with_non_opc_root_fails_closed(self):
        # The OPC content-type map must have exactly the `Types` root in
        # the OPC content-types namespace; anything else is fail-closed.
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        candidate_types = dict(CANDIDATE_ENTRIES)['[Content_Types].xml']
        entries = self.signed_published_entries(candidate_types)
        wrong_root = [(name,
                       data.replace(
                           b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
                           b'<Types xmlns="http://example.invalid/ct">')
                       if name == '[Content_Types].xml' else data)
                      for name, data in entries]
        assert wrong_root != entries
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, zip_bytes(wrong_root)), candidate=candidate)
        self.assertIn('non-OPC [Content_Types].xml root', str(context.exception))

    def test_signed_package_with_forged_declaration_on_other_table_fails_closed(self):
        # A genuine signature Default next to a forged unrelated
        # Override (or vice versa) is an unexplained change: the table
        # NOT carrying the signature declaration must gain nothing.
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        candidate_types = dict(CANDIDATE_ENTRIES)['[Content_Types].xml']
        entries = self.signed_published_entries(candidate_types)
        forged = [(name,
                   data.replace(
                       b'</Types>',
                       b'  <Override PartName="/unrelated.xml" ContentType="application/xml" />\n'
                       b'</Types>')
                   if name == '[Content_Types].xml' else data)
                  for name, data in entries]
        assert forged != entries
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, zip_bytes(forged)), candidate=candidate)
        self.assertIn('not exactly one signature content-type declaration', str(context.exception))

    def test_signed_package_with_correct_override_and_forged_default_fails_closed(self):
        # Regression for the sibling-table truth table: a CORRECT
        # signature Override (the realistic NuGet.org shape) next to a
        # FORGED unrelated Default on the OTHER table (here a fresh
        # 'p7s' Default extension — a second signature declaration
        # smuggled through the sibling table) is an unexplained change
        # and must fail closed, never be accepted as identity-equal.
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        candidate_types = dict(CANDIDATE_ENTRIES)['[Content_Types].xml']
        entries = self.signed_published_entries(candidate_types)
        forged = [(name,
                   data.replace(
                       b'</Types>',
                       b'  <Default Extension="p7s" ContentType="application/pkcs7-signature-placeholder" />\n'
                       b'</Types>')
                   if name == '[Content_Types].xml' else data)
                  for name, data in entries]
        assert forged != entries
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, zip_bytes(forged)), candidate=candidate)
        self.assertIn('not exactly one signature content-type declaration', str(context.exception))

    def test_signed_published_package_with_changed_member_fails_closed(self):
        candidate = zip_bytes(CANDIDATE_ENTRIES)
        candidate_types = dict(CANDIDATE_ENTRIES)['[Content_Types].xml']
        entries = self.signed_published_entries(candidate_types)
        tampered = [(name, data + b'X') if name == 'Ktav.nuspec' else (name, data)
                    for name, data in entries]
        published = zip_bytes(tampered)
        with self.assertRaises(SystemExit) as context:
            self.probe(lambda url: (200, published), candidate=candidate)
        # Signed shape (only the signature member extra) with a tampered
        # payload member: the signed-branch pre-check fires, not the
        # generic member-difference verdict.
        self.assertIn('without exactly the required', str(context.exception))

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

        # ...and 0 for identical (repository-signed) published package.
        candidate_types = dict(CANDIDATE_ENTRIES)['[Content_Types].xml']
        published = zip_bytes(self.signed_published_entries(candidate_types))
        module.fetch = lambda url: (200, published)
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
