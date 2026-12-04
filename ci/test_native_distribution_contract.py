"""Проверить обязательные combined targets и distribution gates в CI."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
FILES = ['ci/check_native_distribution.rb', '.github/workflows/native-distribution.yml', '.github/workflows/windows-gnu-cabi-candidate.yml', '.github/workflows/native-distribution-check.yml', '.github/workflows/nuget-consumer-default-api.yml', '.github/workflows/release.yml', 'scripts/stage_csharp_gnu_release.py', '.github/workflows/nuget-distribution.yml']
GNU = '.github/workflows/windows-gnu-cabi-candidate.yml'
NATIVE = '.github/workflows/native-distribution.yml'
WRAPPER = '.github/workflows/native-distribution-check.yml'
CONSUMER = '.github/workflows/nuget-consumer-default-api.yml'
RELEASE = '.github/workflows/release.yml'
PACK = '.github/workflows/nuget-distribution.yml'


class NativeDistributionContractTests(unittest.TestCase):
    def check(self, path=None, before=None, after=None):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in FILES:
                destination = root / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / name, destination)
            if path is not None:
                destination = root / path
                text = destination.read_text(encoding='utf-8')
                self.assertEqual(text.count(before), 1, 'unique actual workflow mutation anchor')
                destination.write_text(text.replace(before, after), encoding='utf-8')
            return subprocess.run(['ruby', 'ci/check_native_distribution.rb'], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30)

    def reject(self, path, before, after, reason):
        result = self.check(path, before, after)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(reason, result.stderr)

    def test_actual_workflow_preserves_all_six_native_roles(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('C# native source, RID notice layout, runtime and publication contracts verified', result.stdout)

    def test_missing_genuine_gnu_target_is_rejected(self):
        self.reject(GNU, '          - target: aarch64-pc-windows-gnullvm\n            compiler:', '          - target: aarch64-pc-windows-msvc\n            compiler:', 'wrong GNU target matrix')

    def test_missing_source_forwarding_is_rejected(self):
        self.reject(NATIVE, '      source-ref: ${{ inputs.source-ref }}\n', '      source-ref: fixed-unreviewed-source\n', 'GNU source is not forwarded')

    def test_missing_consumer_success_gate_is_rejected(self):
        self.reject(GNU, '    needs: [cabi-gnullvm, dotnet-consumers]\n', '    needs: [cabi-gnullvm]\n', 'missing complete GNU consumer gate')

    def test_wrong_arm_runner_is_rejected(self):
        self.reject(GNU, '          - os: windows-11-arm\n', '          - os: windows-latest\n', 'incomplete genuine dotnet consumer matrix')

    def test_missing_sidecar_role_is_rejected(self):
        self.reject('scripts/stage_csharp_gnu_release.py', "asset.name + '.NOTICE.manifest.json'", "asset.name + '.unexpected.json'", 'missing GNU delivery role .NOTICE.manifest.json')

    def test_missing_publication_dependency_is_rejected(self):
        self.reject(RELEASE, '    needs: [build-native]\n', '    needs: [missing-native]\n', 'NuGet pack lacks native gate')

    def test_broad_release_artifact_selector_is_rejected(self):
        # Reintroducing the historical broad pattern+merge-multiple
        # selector (or any unnamed/pattern download) breaks the exact
        # fourteen-download contract: six named release-asset downloads
        # per run mode, each into its own directory, plus nupkg.
        self.reject(RELEASE, "        if: env.IS_REPLAY != 'true'\n        with:\n          name: release-asset-linux-x64\n          path: release-assets-staging/linux-x64\n", "        if: env.IS_REPLAY != 'true'\n        with:\n          pattern: release-asset-*\n          path: release-assets\n          merge-multiple: true\n", 'unsafe publication artifact selector')

    # --- PR wrapper delegation contract (single consumer job) ---

    def test_wrapper_with_extra_job_is_rejected(self):
        # No duplicated six-RID build/pack may appear in the PR wrapper:
        # exactly one delegating consumer job is allowed.
        self.reject(WRAPPER, 'jobs:\n  consumer-default-api:\n', 'jobs:\n  consumer-default-api:\n  build-native:\n    uses: ./.github/workflows/native-distribution.yml\n', 'exactly one delegating consumer job')

    def test_wrong_consumer_delegation_target_is_rejected(self):
        self.reject(WRAPPER, 'uses: ./.github/workflows/nuget-consumer-default-api.yml', 'uses: ./.github/workflows/nuget-distribution.yml', 'wrong PR consumer delegation')

    def test_redundant_pr_trigger_on_delegated_workflow_is_rejected(self):
        # A pull_request trigger on the delegated workflow would run the
        # six-RID matrix a second time per PR (redundant distribution).
        self.reject(CONSUMER, 'on:\n  workflow_dispatch:\n  workflow_call:\n', 'on:\n  pull_request:\n  workflow_dispatch:\n  workflow_call:\n', 'must not run on pull_request')

    def test_delegated_workflow_missing_dispatch_trigger_key_is_rejected(self):
        # The contract is key PRESENCE on the triggers mapping: the two
        # triggers load as empty (nil) YAML values, so truthiness checks
        # would falsely reject; deleting a trigger KEY is what must fail.
        self.reject(CONSUMER, 'on:\n  workflow_dispatch:\n  workflow_call:\n', 'on:\n  workflow_call:\n', 'missing consumer workflow_call/dispatch contract')

    def test_delegated_workflow_missing_call_trigger_key_is_rejected(self):
        self.reject(CONSUMER, 'on:\n  workflow_dispatch:\n  workflow_call:\n', 'on:\n  workflow_dispatch:\n', 'missing consumer workflow_call/dispatch contract')

    def test_delegated_workflow_dropping_pack_is_rejected(self):
        self.reject(CONSUMER, '  pack:\n', '  packing:\n', 'delegated consumer workflow must contain exactly build-native, pack and the consumer job (no redundant distributions)')

    def test_delegated_build_source_changed_is_rejected(self):
        # `with` cannot reference env, so the PR-head expression is
        # inlined directly in the delegated calls; any other value (a
        # fixed pin or a bare github.sha) must be rejected.
        self.reject(CONSUMER, '  build-native:\n    uses: ./.github/workflows/native-distribution.yml\n    with:\n      source-ref: ${{ github.event.pull_request.head.sha || github.sha }}\n\n  pack:\n', '  build-native:\n    uses: ./.github/workflows/native-distribution.yml\n    with:\n      source-ref: fixed-unreviewed-source\n', 'consumer native workflow source SHA must be pull_request.head.sha (not the github.sha merge commit)')

    def test_delegated_build_source_env_reference_is_rejected(self):
        # No workflow-level SOURCE_REF env entry exists and reusable-
        # workflow `with` cannot use the env context anyway: each
        # delegated call must keep the inlined PR-head expression, and
        # an env.SOURCE_REF reference (which would silently evaluate
        # to empty) must be rejected.
        self.reject(CONSUMER, '  build-native:\n    uses: ./.github/workflows/native-distribution.yml\n    with:\n      source-ref: ${{ github.event.pull_request.head.sha || github.sha }}\n\n  pack:\n', '  build-native:\n    uses: ./.github/workflows/native-distribution.yml\n    with:\n      source-ref: ${{ env.SOURCE_REF }}\n', 'consumer source-ref expressions must be inlined (env.SOURCE_REF does not exist and is unusable in with/env contexts)')

    def test_delegated_pack_source_env_reference_is_rejected(self):
        self.reject(CONSUMER, '  pack:\n    needs: build-native\n    uses: ./.github/workflows/nuget-distribution.yml\n    with:\n      source-ref: ${{ github.event.pull_request.head.sha || github.sha }}\n\n  consumer-default-api:\n', '  pack:\n    needs: build-native\n    uses: ./.github/workflows/nuget-distribution.yml\n    with:\n      source-ref: ${{ env.SOURCE_REF }}\n', 'consumer source-ref expressions must be inlined (env.SOURCE_REF does not exist and is unusable in with/env contexts)')

    def test_delegated_build_source_merge_commit_is_rejected(self):
        # The old contract bug: the delegated native build pinned
        # github.sha, which inside a pull_request-triggered wrapper is
        # the MERGE commit, not the reviewed PR head. The checker must
        # reject exactly that regression with a controlled reason.
        self.reject(CONSUMER, '  build-native:\n    uses: ./.github/workflows/native-distribution.yml\n    with:\n      source-ref: ${{ github.event.pull_request.head.sha || github.sha }}\n\n  pack:\n', '  build-native:\n    uses: ./.github/workflows/native-distribution.yml\n    with:\n      source-ref: ${{ github.sha }}\n', 'consumer native workflow source SHA must be pull_request.head.sha')

    def test_delegated_pack_source_merge_commit_is_rejected(self):
        self.reject(CONSUMER, '  pack:\n    needs: build-native\n    uses: ./.github/workflows/nuget-distribution.yml\n    with:\n      source-ref: ${{ github.event.pull_request.head.sha || github.sha }}\n\n  consumer-default-api:\n', '  pack:\n    needs: build-native\n    uses: ./.github/workflows/nuget-distribution.yml\n    with:\n      source-ref: ${{ github.sha }}\n', 'consumer pack workflow source SHA must be pull_request.head.sha')

    def test_oidc_login_without_preflight_gate_is_rejected(self):
        # An already-identical replay (preflight verdict `identical`)
        # must never request an OIDC token: dropping the preflight gate
        # from the NuGet login would make replay runs depend on OIDC.
        self.reject(RELEASE, "        if: >-\n          inputs.dry-run != 'true' &&\n          steps.nuget-preflight.outputs.verdict == 'not-published'\n        id: nuget-login\n", "        if: inputs.dry-run != 'true'\n        id: nuget-login\n", 'NuGet OIDC login must be gated on both dry-run and the not-published preflight verdict')

    def test_github_release_write_gates_preserved(self):
        # Sanity anchor for the OIDC mutation above: the exact both-gate
        # condition sits on the NuGet login step (the push step carries
        # the same condition text, so anchor on the step id).
        with open(ROOT / RELEASE, encoding='utf-8') as handle:
            text = handle.read()
        self.assertEqual(
            text.count("steps.nuget-preflight.outputs.verdict == 'not-published'\n        id: nuget-login\n"), 1)

    def test_wrapper_without_pull_request_trigger_is_rejected(self):
        # The delegated head-SHA pin is only meaningful when the caller
        # is a pull_request-triggered wrapper: dropping that trigger
        # removes the github.event.pull_request.head.sha contract.
        self.reject(WRAPPER, 'on:\n  pull_request:\n', 'on:\n  workflow_dispatch:\n', 'PR wrapper must be triggered by pull_request')

    def test_delegated_consumer_not_pinned_to_local_pack_source_is_rejected(self):
        self.reject(CONSUMER, '<package pattern="Ktav" />', '<package pattern="Ktav.*" />', 'does not pin the candidate to the local pack source only')

    def test_delegated_consumer_wrong_candidate_version_is_rejected(self):
        self.reject(CONSUMER, 'dotnet add package Ktav --version 0.9.0', 'dotnet add package Ktav --version 0.9.1', 'does not install the exact candidate package version')

    # --- packer package-identity evidence contract ---

    def test_missing_package_identity_upload_is_rejected(self):
        # The packer must upload its own verification JSON (written by
        # scripts/check_native_nupkg.py into $RUNNER_TEMP) as a distinct
        # `nuget-package-identity` artifact with if-no-files-found:
        # error, so every consumer RID can compare the downloaded nupkg
        # against the PACKER-computed digest.
        self.reject(PACK, '          name: nuget-package-identity\n          path: ${{ runner.temp }}/nuget-notice-verification.json\n          if-no-files-found: error\n', '          name: nuget-package-identity-renamed\n          path: ${{ runner.temp }}/nuget-notice-verification.json\n          if-no-files-found: error\n', 'missing packer nuget-package-identity evidence upload')

    def test_weakened_package_identity_upload_is_rejected(self):
        self.reject(PACK, '          name: nuget-package-identity\n          path: ${{ runner.temp }}/nuget-notice-verification.json\n          if-no-files-found: error\n', '          name: nuget-package-identity\n          path: ${{ runner.temp }}/nuget-notice-verification.json\n          if-no-files-found: warn\n', 'missing packer nuget-package-identity evidence upload')

    def test_consumer_missing_identity_download_is_rejected(self):
        self.reject(CONSUMER, '          name: nuget-package-identity\n          path: identity\n', '', 'consumer must download exactly the nupkg and the packer package-identity evidence')

    def test_consumer_identity_source_ref_merge_commit_is_rejected(self):
        # The identity source_ref comparison must target the PR head
        # (falling back to github.sha only when no PR event exists, e.g.
        # a manual dispatch): pinning plain github.sha would compare
        # against the merge commit on PR runs. The expression must be
        # inlined — `jobs.<job_id>.env` cannot reference the env
        # context, so '${{ env.SOURCE_REF }}' is unavailable there too.
        self.reject(CONSUMER, '      EXPECTED_SOURCE_REF: ${{ github.event.pull_request.head.sha || github.sha }}\n', '      EXPECTED_SOURCE_REF: ${{ github.sha }}\n', 'consumer package identity source ref must prefer the PR head over the merge commit')
        self.reject(CONSUMER, '      EXPECTED_SOURCE_REF: ${{ github.event.pull_request.head.sha || github.sha }}\n', '      EXPECTED_SOURCE_REF: ${{ env.SOURCE_REF }}\n', 'consumer source-ref expressions must be inlined (env.SOURCE_REF does not exist and is unusable in with/env contexts)')

    def test_consumer_identity_digest_comparison_removed_is_rejected(self):
        # The consumer must compare the downloaded archive's SHA-256
        # against the PACKER identity JSON's package_sha256 — not merely
        # record its own locally computed hash.
        self.reject(CONSUMER, "identity.get('package_sha256') != package_hash", "identity.get('package_sha256') != locally_recorded_only", 'consumer must verify the downloaded nupkg SHA-256 against the packer identity JSON')

    # --- release.yml publication safety ---

    def test_replay_download_without_source_run_pin_is_rejected(self):
        # Deleting the run-id (or any of the three replay pins) must yield
        # a CONTROLLED rejection ('unsafe replay artifact source'), not a
        # KeyError from Hash#fetch inside the checker.
        self.reject(RELEASE, "        if: env.IS_REPLAY == 'true'\n        with:\n          name: nupkg\n          path: nupkg\n          run-id: ${{ env.SOURCE_RUN_ID }}\n", "        if: env.IS_REPLAY == 'true'\n        with:\n          name: nupkg\n          path: nupkg\n", 'unsafe replay artifact source')

    def test_current_run_download_without_own_directory_is_rejected(self):
        # Each named release-asset artifact must land in its OWN staging
        # directory; merging them (or the nupkg layout) would allow a
        # silent cross-artifact overwrite before the fail-closed assembly
        # and the inventory guard run.
        self.reject(RELEASE, "        if: env.IS_REPLAY != 'true'\n        with:\n          name: release-asset-osx-arm64\n          path: release-assets-staging/osx-arm64\n", "        if: env.IS_REPLAY != 'true'\n        with:\n          name: release-asset-osx-arm64\n          path: release-assets\n", 'unsafe publication artifact selector')

    def test_replay_download_without_github_token_pin_is_rejected(self):
        # The anchor must be UNIQUE: BOTH replay downloads (release
        # assets and nupkg) carry the same run-id/github-token/repository
        # pin triple, so the bare triple matches twice and check() would
        # abort before the checker even runs. The anchor therefore
        # includes the preceding `name: nupkg`/`path: nupkg` lines, and
        # the mutation deletes ONLY the github-token pin (keeping
        # run-id AND repository) — a cross-run unauthenticated download
        # must still be rejected.
        self.reject(RELEASE, "          name: nupkg\n          path: nupkg\n          run-id: ${{ env.SOURCE_RUN_ID }}\n          github-token: ${{ github.token }}\n          repository: ${{ github.repository }}\n", "          name: nupkg\n          path: nupkg\n          run-id: ${{ env.SOURCE_RUN_ID }}\n          repository: ${{ github.repository }}\n", 'unsafe replay artifact source')

    def test_release_checkout_removal_is_rejected(self):
        # Removing the checkout (or moving it after the downloads, which
        # this mutation approximates by deleting it) must fail closed:
        # checkout MUST precede download-artifact or it can wipe the
        # downloaded artifacts, and the preflight helper needs ci/.
        # Anchor matches the actual block including the workflow-revision
        # ref pin added to the release checkout.
        self.reject(RELEASE, '      - uses: actions/checkout@v4\n        with:\n          # Pin the checked-out preflight helper (ci/) to the exact\n          # workflow revision (github.sha). On a normal tag push this is\n          # the tag commit; on a replay dispatch it is the dispatched\n          # workflow revision, which embeds the current ci/ helper —\n          # historical tag commits may predate ci/check_nuget_published.py.\n          # Artifact binding stays tied to the validated tag SHA.\n          ref: ${{ github.sha }}\n          persist-credentials: false\n', '', 'checkout must precede the artifact downloads')

    def test_release_checkout_pinned_to_tag_commit_is_rejected(self):
        # The checkout running the preflight helper must be the exact
        # workflow revision (github.sha), never the historical tag_commit:
        # a replay against a tag predating ci/check_nuget_published.py
        # would fail to find the helper.
        self.reject(RELEASE, "          ref: ${{ github.sha }}\n          persist-credentials: false\n", "          ref: ${{ steps.verify-target.outputs.tag_commit }}\n          persist-credentials: false\n", 'release checkout must be pinned to the workflow revision')

    def test_release_preflight_removal_is_rejected(self):
        self.reject(RELEASE, '        id: nuget-preflight\n', '        id: nuget-preflight-renamed\n', 'missing unconditional fail-closed NuGet publication preflight')

    def test_removed_exact_release_tag_guard_is_rejected(self):
        # The verifier must fail closed BEFORE any ref lookup unless the
        # release tag is exactly v0.9.0 (pack's check_native_nupkg.py
        # normally enforces this; replay skips pack, so a different
        # existing tag at the same commit plus a matching artifact must
        # not bypass the tag/version identity).
        # Mutate the GUARD itself: replacing the exact allowed branch
        # `v0.9.0) ;;` with a wildcard makes every tag accepted, so the
        # checker must reject on the missing guard structure (not just
        # the error string).
        self.reject(RELEASE, 'v0.9.0) ;;', '*) ;;', 'release verifier must keep an exact allowed `v0.9.0) ;;` case branch (a wildcard-accepted tag bypasses the exact tag guard)')

    def test_weakened_tag_lookup_is_rejected(self):
        # The release target MUST be verified as an EXISTING tag ref
        # (git/ref/tags/<tag>); the old commits/<tag> lookup resolved
        # branches and bare SHAs and must never come back.
        self.reject(RELEASE, 'git/ref/tags/$RELEASE_TAG', 'commits/$RELEASE_TAG', 'missing exact EXISTING tag-ref release-target verification')

    def test_unvalidated_target_commitish_is_rejected(self):
        self.reject(RELEASE, 'target_commitish: ${{ steps.verify-target.outputs.tag_commit }}', 'target_commitish: ${{ github.sha }}', 'target_commitish must be the validated tag commit, never github.sha')

    def test_release_write_without_dry_run_gate_is_rejected(self):
        self.reject(RELEASE, "      - name: Create / update GitHub Release\n        # Write step: skipped entirely on dry-run validation.\n        if: inputs.dry-run != 'true'\n", '      - name: Create / update GitHub Release\n', 'GitHub Release write must be gated on dry-run')

    def test_dry_run_job_skip_is_rejected(self):
        # dry-run=true must NOT skip the release job (validate-only
        # replay path): the job runs the full validation chain and only
        # the write steps are gated.
        self.reject(RELEASE, "      (needs.pack.result == 'success' || needs.pack.result == 'skipped')", "      (needs.pack.result == 'success' || needs.pack.result == 'skipped') &&\n      inputs.dry-run != 'true'", 'release job must NOT be skipped by dry-run')

    def test_collision_assembly_guard_removal_is_rejected(self):
        # The assembly step must keep the explicit filesystem duplicate
        # check (`[ -e "$dest" ]` with a fail-closed exit before the
        # copy): without it, a second artifact carrying an unexpected
        # copy of a release asset would silently overwrite the expected
        # file before the inventory guard runs. Mutating the check (not
        # just the refusal message) must be rejected by the static
        # checker with the controlled assembly-guard reason.
        self.reject(RELEASE, '              if [ -e "$dest" ]; then\n', '              if false && [ -e "$dest" ]; then\n', 'missing fail-closed release-assets assembly step')


if __name__ == '__main__':
    unittest.main()
