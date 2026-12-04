"""Preflight identity check for the already-published Ktav NuGet version.

Called by release.yml BEFORE any publication writes (GitHub Release
creation/update and `dotnet nuget push`). Contract:

* Query the exact package/version from the NuGet flat container.
* 404 (confirmed absence of that exact package/version) -> allow the
  publication to proceed; print `not-published` and exit 0.
* 200 and the published package is IDENTITY-EQUAL to the candidate ->
  print `identical` and exit 0. The caller skips the push; the release
  flow may continue. Identity equality means: the published ZIP has the
  exact same member-name multiset as the candidate, except for at most
  ONE extra `.signature.p7s` member (the OPC repository-signature part
  NuGet.org appends at upload time), every shared member's bytes are
  byte-for-byte identical, and — for a signed package — the ONLY
  permitted shared-member difference is the signature content-type
  declaration added to `[Content_Types].xml` (the OPC content-type map
  must declare the new .signature.p7s part; see
  verify_signature_content_types). No container-level or member-level
  hashing is used anywhere: identity is proven by byte-for-byte member
  comparison, so hashes can never mask a differing payload.
* Any other HTTP status (including redirect statuses 301/302/307/308 —
  redirects are never followed),
  any network failure, duplicate ZIP members,
  missing members, unexpected extra members, or differing member bytes
  -> fail closed: nonzero exit, no publication write.

Exit codes: 0 = a successful verdict (`not-published` or `identical`,
disambiguated by stdout); anything else is a hard failure.
"""

import io
import sys
import zipfile
import urllib.error
import urllib.request

FLAT_CONTAINER_TEMPLATE = (
    'https://api.nuget.org/v3-flatcontainer/{lower_id}/{version}/{lower_id}.{version}.nupkg'
)

# The OPC digital-signature part added by a repository signature
# (NuGet.org signs packages on upload). The NuGet signing format stores
# it as this single ZIP member (per the NuGet signed-package
# verification format, OPC Digital Signature structure).
SIGNATURE_MEMBER = '.signature.p7s'


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Redirect policy: NEVER follow. Returning None from redirect_request
    makes urlopen raise HTTPError with the original 3xx status, so the
    preflight sees e.g. 301/302/307/308 and probe() rejects it as an
    unexpected HTTP status (fail-closed) instead of trusting a redirect
    target."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


# Opener with redirects disabled; replaced wholesale by tests (no network).
_OPENER = urllib.request.build_opener(_NoRedirect())


def fetch(url, timeout=120):
    """Return (status, body-or-None) without raising. Any network-level
    failure is reported as status None (fail-closed upstream), and the
    same applies to injected fetch functions that raise. Redirects are
    NOT followed: the original 3xx status is returned and rejected."""
    try:
        request = urllib.request.Request(url, method='GET')
        with _OPENER.open(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        try:
            error.read()
        except Exception:
            pass
        return error.code, None
    except Exception:
        return None, None


def members(archive_bytes, label):
    """Return {name: bytes} for every ZIP member, failing closed on
    duplicate member names or unreadable archives."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(archive_bytes))
    except Exception as error:
        raise SystemExit('preflight: %s is not a readable ZIP container: %s' % (label, error))
    names = archive.namelist()
    seen = {}
    for name in names:
        if name in seen:
            raise SystemExit(
                'preflight: %s contains duplicate ZIP member %r (fail-closed)' % (label, name))
        seen[name] = archive.read(name)
    return seen


CONTENT_TYPES_MEMBER = '[Content_Types].xml'
SIGNATURE_PART_NAME = '/.signature.p7s'
SIGNATURE_EXTENSION = 'p7s'


CONTENT_TYPES_NS = 'http://schemas.openxmlformats.org/package/2006/content-types'
CONTENT_TYPES_ROOT_TAG = '{%s}Types' % CONTENT_TYPES_NS
CONTENT_TYPES_DEFAULT_TAG = '{%s}Default' % CONTENT_TYPES_NS
CONTENT_TYPES_OVERRIDE_TAG = '{%s}Override' % CONTENT_TYPES_NS
DEFAULT_ATTRS = frozenset(('Extension', 'ContentType'))
OVERRIDE_ATTRS = frozenset(('PartName', 'ContentType'))


def _whitespace_only(text):
    return text is None or not text.strip()


def _parse_content_types(data, label):
    """Parse an OPC [Content_Types].xml into ({Extension: ContentType},
    {PartName: ContentType}, root-attribute map). Fail closed on
    anything unparseable, a root that is not exactly the OPC `Types`
    element in the `http://schemas.openxmlformats.org/package/2006/
    content-types` namespace, duplicate declarations, missing
    attributes, nested child elements inside a declaration, or
    non-whitespace text/tail content. The root-attribute map is
    returned so the signature comparison can require it unchanged
    between candidate and published; OPC `Types` legitimately carries
    no attributes on real packages, and ANY root attribute appearing
    only on the published side is a fail-closed difference. Whitespace
    (pretty-printing) between declarations is accepted; any other text
    is data and fails closed."""
    import xml.etree.ElementTree as ElementTree
    try:
        root = ElementTree.fromstring(data)
    except Exception as error:
        raise SystemExit(
            'preflight: %s has an unparsable [Content_Types].xml (fail-closed): %s'
            % (label, error))
    if root.tag != CONTENT_TYPES_ROOT_TAG:
        raise SystemExit(
            'preflight: %s has a non-OPC [Content_Types].xml root %r '
            '(expected {%s}Types) (fail-closed)'
            % (label, root.tag,
               CONTENT_TYPES_ROOT_TAG[1:CONTENT_TYPES_ROOT_TAG.index('}')]))
    if not _whitespace_only(root.text):
        raise SystemExit(
            'preflight: %s has non-whitespace text inside the [Content_Types].xml '
            'root element (fail-closed)' % label)
    if not _whitespace_only(root.tail):
        raise SystemExit(
            'preflight: %s has trailing data after the [Content_Types].xml root '
            'element (fail-closed)' % label)
    defaults = {}
    overrides = {}
    for element in root:
        if not _whitespace_only(element.text) or not _whitespace_only(element.tail):
            raise SystemExit(
                'preflight: %s has non-whitespace text inside or after a '
                '[Content_Types].xml declaration (fail-closed)' % label)
        if len(element):
            raise SystemExit(
                'preflight: %s has a nested child element inside an OPC '
                '[Content_Types].xml declaration %r (declarations must be empty '
                'leaves) (fail-closed)' % (label, element.tag))
        # Children are matched by FULL expanded QName: a foreign-namespace
        # element (e.g. `<evil:Override …>`) is NOT an OPC declaration and
        # must fail closed, never be dispatched by local name.
        if element.tag == CONTENT_TYPES_DEFAULT_TAG:
            attrs, key_attr, table = DEFAULT_ATTRS, 'Extension', defaults
        elif element.tag == CONTENT_TYPES_OVERRIDE_TAG:
            attrs, key_attr, table = OVERRIDE_ATTRS, 'PartName', overrides
        else:
            raise SystemExit(
                'preflight: %s has an unexpected [Content_Types].xml child element %r '
                '(only {%s}Default and {%s}Override are OPC declarations) (fail-closed)'
                % (label, element.tag, CONTENT_TYPES_NS, CONTENT_TYPES_NS))
        # Exact attribute-name set: every attribute must be an unqualified
        # OPC attribute of this element kind; foreign, namespaced, extra or
        # missing attributes fail closed (otherwise an attribute could
        # quietly widen the map past the declaration diff).
        attr_names = set(element.attrib)
        if attr_names != attrs or any('}' in name for name in attr_names):
            raise SystemExit(
                'preflight: %s has an OPC declaration with unexpected attributes %r '
                '(expected exactly unqualified %r) (fail-closed)'
                % (label, sorted(element.attrib), sorted(attrs)))
        key, content_type = element.get(key_attr), element.get('ContentType')
        if not key or not content_type or key in table:
            raise SystemExit(
                'preflight: %s has a malformed or duplicate %s content-type '
                'declaration (fail-closed)' % (label, key_attr))
        table[key] = content_type
    return defaults, overrides, dict(root.attrib)


def verify_signature_content_types(candidate_xml, published_xml):
    """Fail closed unless published_xml is candidate_xml plus EXACTLY
    ONE new content-type declaration that targets the .signature.p7s
    part (an Override with PartName '/.signature.p7s' or a Default with
    Extension 'p7s') and every other declaration is unchanged.

    LIMITATION (reported, deliberate): the exact MIME label NuGet writes
    for the signature part is NOT pinned here — it cannot be confirmed
    from offline knowledge and must not be invented. The structural
    shape (only the signature declaration added, nothing else touched)
    is strictly enforced instead; the declared ContentType value is
    carried through unchanged but not validated against a guessed
    constant. Payload members are compared byte-for-byte elsewhere, so
    no hash can mask a differing payload."""
    (candidate_defaults, candidate_overrides,
     candidate_root_attrs) = _parse_content_types(candidate_xml, 'candidate package')
    (published_defaults, published_overrides,
     published_root_attrs) = _parse_content_types(published_xml, 'published package')
    # The root attribute map must be EXACTLY equal: a new root attribute
    # next to the signature declaration is an unexplained change and
    # fails closed (a signature never needs to add root attributes).
    if published_root_attrs != candidate_root_attrs:
        raise SystemExit(
            'preflight: the [Content_Types].xml root attributes changed on the signed '
            'published package: %r -> %r (fail-closed)'
            % (candidate_root_attrs, published_root_attrs))

    new_defaults = {k: v for k, v in published_defaults.items() if candidate_defaults.get(k) != v}
    changed_defaults = {k: v for k, v in published_defaults.items()
                        if k in candidate_defaults and candidate_defaults[k] != v}
    removed_defaults = set(candidate_defaults) - set(published_defaults)
    new_overrides = {k: v for k, v in published_overrides.items() if candidate_overrides.get(k) != v}
    changed_overrides = {k: v for k, v in published_overrides.items()
                         if k in candidate_overrides and candidate_overrides[k] != v}
    removed_overrides = set(candidate_overrides) - set(published_overrides)

    signature_defaults = (
        set(new_defaults) == {SIGNATURE_EXTENSION} and not changed_defaults)
    # Order-independence: list(new_overrides) would depend on the
    # ZIP/XML declaration order of the Override elements, so the
    # membership test is a SET comparison — any additional Override
    # next to the signature declaration is rejected regardless of
    # where it appears in the document.
    signature_overrides = (
        set(new_overrides) == {SIGNATURE_PART_NAME} and not changed_overrides)
    # Exactly one table may carry the signature declaration, and the
    # OTHER table must contribute NO new declarations at all: a forged
    # unrelated declaration on the sibling table next to a genuine
    # signature declaration is an unexplained change and fails closed.
    if signature_defaults:
        unrelated_declarations = set(new_overrides)
    elif signature_overrides:
        unrelated_declarations = set(new_defaults)
    else:
        unrelated_declarations = {'<no signature declaration>'}
    if (unrelated_declarations
            or removed_defaults or removed_overrides
            or changed_defaults or changed_overrides):
        raise SystemExit(
            'preflight: the [Content_Types].xml change on the signed published package is not '
            'exactly one signature content-type declaration (fail-closed); candidate defaults '
            '%r -> %r, overrides %r -> %r'
            % (candidate_defaults, published_defaults, candidate_overrides, published_overrides))
    if not new_defaults and not new_overrides:
        raise SystemExit(
            'preflight: signed published package changed [Content_Types].xml without adding any '
            'signature content-type declaration (fail-closed)')


def package_identity(candidate_bytes, published_bytes):
    """Return True when the published package is identity-equal to the
    candidate under the rule documented in the module docstring: same
    member-name multiset (modulo at most one extra .signature.p7s on the
    published side), byte-identical contents for every shared member,
    and — the signature member is accepted ONLY together with exactly
    the signature content-type declaration added to [Content_Types].xml
    (checked structurally by verify_signature_content_types); a bare
    signature member without that map change is fail-closed. NO claim
    is made
    about ZIP container bytes, entry order or compression — repository
    signing legitimately alters those. NO hashing is used: all payload
    identity is byte-for-byte. Both sides are ALWAYS parsed and checked
    for duplicate ZIP members first (fail-closed), even when the
    containers are byte-identical; the byte-identical case is only then
    accepted as trivially identical."""
    candidate = members(candidate_bytes, 'candidate package')
    published = members(published_bytes, 'published package')
    if published_bytes == candidate_bytes:
        return True  # byte-identical containers with unique parsed members
    extra = set(published) - set(candidate)
    missing = set(candidate) - set(published)
    if missing:
        raise SystemExit(
            'preflight: published package lacks candidate members %r (fail-closed)'
            % sorted(missing))
    if extra - {SIGNATURE_MEMBER}:
        raise SystemExit(
            'preflight: published package carries unexpected extra members %r (fail-closed)'
            % sorted(extra - {SIGNATURE_MEMBER}))
    differing = [name for name in candidate if candidate[name] != published[name]]
    if extra == {SIGNATURE_MEMBER}:
        # The ONLY shape a repository-signed package may take: the
        # appended signature part AND its OPC content-type declaration
        # added to [Content_Types].xml. A bare signature member with an
        # unchanged (or otherwise-changed) map is NOT a shape real
        # signing produces — fail closed even when every payload byte
        # is identical.
        if differing != [CONTENT_TYPES_MEMBER]:
            raise SystemExit(
                'preflight: published package appends %r without exactly the required '
                '%s change (shared-member differences: %r); a genuine repository signature '
                'declares its part in the OPC content-type map (fail-closed)'
                % (SIGNATURE_MEMBER, CONTENT_TYPES_MEMBER, sorted(differing) or 'none'))
        verify_signature_content_types(
            candidate[CONTENT_TYPES_MEMBER], published[CONTENT_TYPES_MEMBER])
        return True
    if differing:
        raise SystemExit(
            'preflight: published package members differ from the candidate: %r; '
            'refusing any publication write' % sorted(differing))
    # extra is empty here: container bytes changed without any member
    # difference explaining it — fail closed.
    raise SystemExit(
        'preflight: published package container differs from the candidate without a '
        'repository signature and without member differences (fail-closed)')


def probe(fetch_fn, candidate_bytes, package_id, version):
    """Core decision function (injectable for tests). Returns the verdict
    string ('not-published' or 'identical') or raises SystemExit. An
    injected fetch that raises an unexpected exception (instead of
    returning a status) also fails closed."""
    lower_id = package_id.lower()
    url = FLAT_CONTAINER_TEMPLATE.format(lower_id=lower_id, version=version)
    try:
        status, body = fetch_fn(url)
    except SystemExit:
        raise
    except Exception as error:
        raise SystemExit('preflight: network failure querying %s (fail-closed): %r' % (url, error))
    if status is None:
        raise SystemExit('preflight: network failure querying %s (fail-closed)' % url)
    if status == 404:
        return 'not-published'
    if status != 200 or body is None:
        raise SystemExit('preflight: unexpected HTTP status %r from %s (fail-closed)' % (status, url))
    package_identity(candidate_bytes, body)
    return 'identical'


def main(argv):
    if len(argv) != 4:
        print('usage: check_nuget_published.py <candidate.nupkg> <PackageId> <Version>', file=sys.stderr)
        return 2
    candidate_path, package_id, version = argv[1], argv[2], argv[3]
    try:
        with open(candidate_path, 'rb') as handle:
            candidate = handle.read()
    except OSError as error:
        print('preflight: cannot read candidate package: %s' % error, file=sys.stderr)
        return 2
    try:
        verdict = probe(fetch, candidate, package_id, version)
    except SystemExit as error:
        print(error, file=sys.stderr)
        return 1
    print(verdict)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
