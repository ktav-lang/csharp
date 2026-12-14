"""Preflight identity check for the already-published Ktav NuGet version.

Called by release.yml BEFORE any publication writes (GitHub Release
creation/update and `dotnet nuget push`). Contract:

* Query the exact package/version from the NuGet flat container.
* 404 (confirmed absence of that exact package/version) -> allow the
  publication to proceed; print `not-published` and exit 0.
* 200 and the published package is IDENTITY-EQUAL to the candidate ->
  print `identical` and exit 0. The caller skips the push; the release
  flow may continue. Identity equality means: both containers parse as
  valid ZIPs with no duplicate members AND the container bytes are
  byte-for-byte identical. No container-level or member-level hashing
  is used anywhere: every remaining comparison is byte-for-byte, so
  hashes can never mask a differing payload.
* SIGNED PACKAGES (fail closed, deliberate): a real signed `.nupkg`
  specimen does not exist in this tree, so the exact format and
  identity rules of a repository-signed NuGet package are UNVERIFIED.
  If the candidate and published containers differ at all and either
  side carries a `.signature.p7s` member, the preflight FAILS CLOSED:
  signed NuGet format/identity cannot be accepted until verified
  against a real signed/unsigned pair. Nothing is normalized or ignored
  by XML structure and no guessed MIME/Content-Type value is accepted.
  Once a real pair has been obtained and reviewed, the accepted signed
  format can be encoded here explicitly.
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

# A repository digital signature (NuGet.org signs packages on upload)
# stores its part as this ZIP member. The EXACT signed-container format
# is unverified offline: until a real signed/unsigned pair is obtained
# and reviewed, any non-byte-identical package carrying this member is
# rejected (fail closed) — no XML/Content-Type normalization, no
# guessed MIME labels, no synthetic acceptance.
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


def package_identity(candidate_bytes, published_bytes):
    """Return True when the published package is identity-equal to the
    candidate: both sides parse as valid ZIPs with no duplicate members
    FIRST (fail-closed even when the containers are byte-identical),
    then the container bytes must be byte-for-byte identical — nothing
    less is accepted.

    CONSERVATIVE SIGNED-PACKAGE POLICY: no real signed `.nupkg` exists
    in this tree, so the repository-signature format/identity is
    UNVERIFIED. Any non-byte-identical comparison where either side
    carries a `.signature.p7s` member fails closed with an explicit
    SystemExit; nothing is normalized or ignored by XML structure and
    no guessed MIME/Content-Type value is accepted. Until a real
    signed/unsigned pair is obtained and reviewed, no accepted signed
    format is encoded here. All other payload-member comparisons remain
    byte-for-byte with NO hashing."""
    candidate = members(candidate_bytes, 'candidate package')
    published = members(published_bytes, 'published package')
    if published_bytes == candidate_bytes:
        return True  # byte-identical containers with unique parsed members
    if SIGNATURE_MEMBER in candidate or SIGNATURE_MEMBER in published:
        raise SystemExit(
            'preflight: the candidate/published containers differ and carry a %r '
            'repository-signature member; signed NuGet format/identity cannot be '
            'accepted until verified against a real signed/unsigned package pair '
            '(fail-closed: no XML normalization, no guessed MIME labels, no '
            'synthetic acceptance)' % SIGNATURE_MEMBER)
    extra = set(published) - set(candidate)
    missing = set(candidate) - set(published)
    if missing:
        raise SystemExit(
            'preflight: published package lacks candidate members %r (fail-closed)'
            % sorted(missing))
    if extra:
        raise SystemExit(
            'preflight: published package carries unexpected extra members %r (fail-closed)'
            % sorted(extra))
    differing = [name for name in candidate if candidate[name] != published[name]]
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
