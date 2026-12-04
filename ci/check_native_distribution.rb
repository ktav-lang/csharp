require 'yaml'

path = './.github/workflows/native-distribution.yml'
workflow = YAML.load_file(path)
triggers = workflow['on'] || workflow[true]
abort 'missing native workflow contract' unless triggers.fetch('workflow_call').fetch('inputs').fetch('source-ref').fetch('required')
job = workflow.fetch('jobs').fetch('build-native')
settings = job.fetch('strategy').fetch('matrix').fetch('settings')
expected = {
  'x86_64-unknown-linux-gnu' => ['linux-x64', 'libktav_cabi-linux-amd64.so'],
  'aarch64-unknown-linux-gnu' => ['linux-arm64', 'libktav_cabi-linux-arm64.so'],
  'x86_64-apple-darwin' => ['osx-x64', 'libktav_cabi-darwin-amd64.dylib'],
  'aarch64-apple-darwin' => ['osx-arm64', 'libktav_cabi-darwin-arm64.dylib'],
  'x86_64-pc-windows-gnullvm' => ['win-x64', 'ktav_cabi-windows-amd64.dll'],
  'aarch64-pc-windows-gnullvm' => ['win-arm64', 'ktav_cabi-windows-arm64.dll']
}
gnu_path = './.github/workflows/windows-gnu-cabi-candidate.yml'
gnu_call = workflow.fetch('jobs').fetch('windows-gnu')
abort 'wrong GNU producer caller' unless gnu_call.fetch('uses') == gnu_path
abort 'GNU source is not forwarded' unless gnu_call.fetch('with').fetch('source-ref') == '${{ inputs.source-ref }}'
gnu = YAML.load_file(gnu_path)
gnu_triggers = gnu['on'] || gnu[true]
abort 'missing GNU exact-source contract' unless gnu_triggers.fetch('workflow_call').fetch('inputs').fetch('source-ref').fetch('required')
abort 'duplicate GNU PR producer' if gnu_triggers.key?('pull_request')
gnu_jobs = gnu.fetch('jobs')
gnu_targets = gnu_jobs.fetch('cabi-gnullvm').fetch('strategy').fetch('matrix').fetch('include').map { |item| item.fetch('target') }
abort 'wrong GNU target matrix' unless gnu_targets.sort == %w[x86_64-pc-windows-gnullvm aarch64-pc-windows-gnullvm].sort
consumers = gnu_jobs.fetch('dotnet-consumers')
abort 'missing GNU producer dependency' unless consumers.fetch('needs') == 'cabi-gnullvm'
actual = consumers.fetch('strategy').fetch('matrix').fetch('include').map { |item| [item.fetch('os'), item.fetch('arch'), item.fetch('target')] }
required = [['windows-latest', 'x64', 'x86_64-pc-windows-gnullvm'], ['windows-11-arm', 'arm64', 'aarch64-pc-windows-gnullvm']]
abort 'incomplete genuine dotnet consumer matrix' unless actual.sort == required.sort
staging = gnu_jobs.fetch('stage-release')
abort 'missing complete GNU consumer gate' unless staging.fetch('needs').sort == %w[cabi-gnullvm dotnet-consumers].sort
windows = staging.fetch('strategy').fetch('matrix').fetch('settings')
abort 'native target/RID/asset mapping changed' unless settings.length == 4 && windows.length == 2 && (settings + windows).to_h { |item| [item.fetch('target'), [item.fetch('rid'), item.fetch('asset')]] } == expected
steps = staging.fetch('steps')
abort 'missing GNU staging command' unless steps.any? { |item| item['run'].to_s.include?('python -I scripts/stage_csharp_gnu_release.py') && !item.key?('if') && !item['continue-on-error'] }
outputs = steps.select { |item| item['uses'].to_s.start_with?('actions/upload-artifact@') }
abort 'wrong GNU raw/RID artifact roles' unless outputs.length == 2 && outputs.map { |item| item.fetch('with').fetch('name') }.sort == ['release-asset-${{ matrix.settings.rid }}', 'runtimes-${{ matrix.settings.rid }}'].sort && outputs.all? { |item| !item.key?('if') && !item['continue-on-error'] && item.fetch('with').fetch('if-no-files-found') == 'error' }
raw = outputs.find { |item| item.fetch('with').fetch('name').start_with?('release-asset-') }
abort 'missing GNU raw notice sidecars' unless raw.fetch('with').fetch('path').include?('.NOTICE.json') && raw.fetch('with').fetch('path').include?('.NOTICE.manifest.json')
rid = outputs.find { |item| item.fetch('with').fetch('name').start_with?('runtimes-') }
abort 'wrong GNU RID layout' unless rid.fetch('with').fetch('path') == '${{ runner.temp }}/csharp-gnu-release/runtimes/'
stager = File.read('scripts/stage_csharp_gnu_release.py')
%w[ktav_cabi-windows-amd64.dll ktav_cabi-windows-arm64.dll .NOTICE.json .NOTICE.manifest.json native/ktav_cabi.dll NOTICE.manifest.json check_embedded_notices.py source_ref target].each do |role|
  abort "missing GNU delivery role #{role}" unless stager.include?(role)
end
caller_path = './.github/workflows/native-distribution-check.yml'
pack_path = './.github/workflows/nuget-distribution.yml'
wrapper_doc = YAML.load_file(caller_path)
wrapper_triggers = wrapper_doc['on'] || wrapper_doc[true]
wrapper_jobs = wrapper_doc.fetch('jobs')
abort 'PR wrapper must be triggered by pull_request (the caller supplies github.event.pull_request.head.sha downstream)' unless wrapper_triggers.is_a?(Hash) && wrapper_triggers.key?('pull_request')
abort 'PR wrapper must contain exactly one delegating consumer job (no duplicated six-RID native build/pack in the PR path)' unless wrapper_jobs.keys == ['consumer-default-api']
consumer_call = wrapper_jobs.fetch('consumer-default-api')
consumer_path = './.github/workflows/nuget-consumer-default-api.yml'
abort 'wrong PR consumer delegation' unless consumer_call.fetch('uses') == consumer_path
consumer = YAML.load_file(consumer_path)
consumer_triggers = consumer['on'] || consumer[true]
abort 'delegated consumer workflow must not run on pull_request (it is the single PR-time check via delegation only, so no doubled matrices)' if consumer_triggers.key?('pull_request')
abort 'missing consumer workflow_call/dispatch contract' unless consumer_triggers.is_a?(Hash) && consumer_triggers.key?('workflow_call') && consumer_triggers.key?('workflow_dispatch')
consumer_jobs = consumer.fetch('jobs')
abort 'delegated consumer workflow must contain exactly build-native, pack and the consumer job (no redundant distributions)' unless consumer_jobs.keys.sort == %w[build-native consumer-default-api pack].sort
# No workflow-level SOURCE_REF env entry exists: reusable-workflow
# `with` and `jobs.<job_id>.env` cannot reference the env context, so
# every source-ref use (the two delegated calls and the
# EXPECTED_SOURCE_REF identity gate) inlines the PR-head expression
# directly: the reviewed PR head on pull_request runs, github.sha on a
# manual workflow_dispatch (where no PR event exists). A bare
# github.sha would pin the merge commit on PR runs, and an
# env.SOURCE_REF reference would silently evaluate to empty.
consumer_text = File.read(consumer_path)
consumer_native = consumer_jobs.fetch('build-native')
abort 'delegated native build differs from the CI producer' unless consumer_native.fetch('uses') == path
consumer_pack = consumer_jobs.fetch('pack')
actual_source_refs = [
  consumer_native.fetch('with').fetch('source-ref'),
  consumer_pack.fetch('with').fetch('source-ref'),
  consumer_jobs.fetch('consumer-default-api').fetch('env').fetch('EXPECTED_SOURCE_REF')
]
abort 'consumer source-ref expressions must be inlined (env.SOURCE_REF does not exist and is unusable in with/env contexts)' if actual_source_refs.any? { |value| value.to_s.include?('env.SOURCE_REF') }
abort 'consumer native workflow source SHA must be pull_request.head.sha (not the github.sha merge commit)' unless consumer_native.fetch('with').fetch('source-ref') == '${{ github.event.pull_request.head.sha || github.sha }}'
# Check the PARSED source-ref values, never the raw workflow text (a
# YAML comment may legitimately mention env.SOURCE_REF): the env-context
# guard above runs for all three actual values BEFORE either exact-
# equality gate below.
abort 'delegated NuGet pack differs from the CI producer' unless consumer_pack.fetch('uses') == pack_path && Array(consumer_pack.fetch('needs')).include?('build-native')
abort 'consumer pack workflow source SHA must be pull_request.head.sha (not the github.sha merge commit)' unless consumer_pack.fetch('with').fetch('source-ref') == '${{ github.event.pull_request.head.sha || github.sha }}'
abort 'delegated consumer must run after the pack' unless Array(consumer_jobs.fetch('consumer-default-api').fetch('needs')).include?('pack')
consumer_rids = consumer_jobs.fetch('consumer-default-api').fetch('strategy').fetch('matrix').fetch('include').map { |item| item.fetch('rid') }.sort
abort 'delegated consumer matrix is not the six genuine RIDs' unless consumer_rids == expected.values.map { |pair| pair.first }.sort
abort 'delegated consumer does not install the exact candidate package version' unless consumer_text.include?('dotnet add package Ktav --version 0.9.0')
abort 'delegated consumer does not pin the candidate to the local pack source only' unless consumer_text.include?('<package pattern="Ktav" />')
# Package identity contract: the consumer must download exactly the
# nupkg AND the packer's nuget-package-identity evidence, pin the
# expected source commit to the PR head (falling back to github.sha
# only for a manual dispatch, where no PR event exists), and fail
# closed unless the downloaded archive's SHA-256, package name,
# schema_version and source_ref all equal the PACKER-computed identity
# JSON — never a digest computed only inside the consumer.
consumer_job = consumer_jobs.fetch('consumer-default-api')
consumer_downloads = consumer_job.fetch('steps').select { |step| step['uses'].to_s.start_with?('actions/download-artifact@') }
abort 'consumer must download exactly the nupkg and the packer package-identity evidence' unless consumer_downloads.map { |step| step.fetch('with').slice('name', 'path') } == [{ 'name' => 'nupkg', 'path' => 'pkg' }, { 'name' => 'nuget-package-identity', 'path' => 'identity' }]
abort 'consumer package identity source ref must prefer the PR head over the merge commit (github.sha is the merge SHA on pull_request events)' unless consumer_job.fetch('env').fetch('EXPECTED_SOURCE_REF') == '${{ github.event.pull_request.head.sha || github.sha }}'
abort 'consumer must verify the downloaded nupkg SHA-256 against the packer identity JSON' unless consumer_text.include?("identity.get('package_sha256') != package_hash") && consumer_text.include?("identity.get('package') != os.path.basename(package)") && consumer_text.include?("identity.get('schema_version') != 1") && consumer_text.include?("identity.get('source_ref') != expected_source") && consumer_text.include?("os.path.join('identity', 'nuget-notice-verification.json')")
abort 'consumer must report the verified package digest per RID in the step summary' unless consumer_text.include?('GITHUB_STEP_SUMMARY') && consumer_text.include?('packer identity package_sha256')
# The PR wrapper runs on pull_request, so the source-ref forwarded to
# the delegated calls resolves to the caller's PR head (the old
# explicit forward); '${{ github.sha }}' would pin the merge commit
# instead. Neither reusable-workflow `with` nor `jobs.<job_id>.env`
# can use the env context, so the PR-head expression is checked INLINE
# in the delegated calls AND in the job-level EXPECTED_SOURCE_REF gate.
abort 'native CI source must not replay the historical 0.8.1 evidence pin as new proof' if consumer_native.fetch('with').fetch('source-ref') == '85ae0b1a1fbb67460ac501099ef0739797f786d6'
release = YAML.load_file('.github/workflows/release.yml').fetch('jobs')
abort 'production build differs from CI' unless release.fetch('build-native').fetch('uses') == path && release.fetch('build-native').fetch('with').fetch('source-ref') == '${{ github.sha }}'
abort 'NuGet pack lacks native gate' unless Array(release.fetch('pack').fetch('needs')).include?('build-native')
abort 'publication lacks package gate' unless Array(release.fetch('release').fetch('needs')).include?('pack')
downloads = release.fetch('release').fetch('steps').select { |step| step['uses'].to_s.start_with?('actions/download-artifact@') }
# FOURTEEN downloads: current-run (six EXACT release-asset names + nupkg)
# and replay (six + nupkg), in that order. Each required release-asset
# name is downloaded by NAME into its OWN staging directory — a broad
# `pattern:`/`merge-multiple:` selector can never appear here (it would
# let extra matching artifacts overwrite expected release assets).
rids = %w[linux-x64 linux-arm64 osx-x64 osx-arm64 win-x64 win-arm64]
# Current run: six release assets THEN nupkg; replay: the same six
# assets THEN nupkg — exactly the order declared in release.yml.
expected_downloads = (
  rids.map { |rid| { 'name' => "release-asset-#{rid}", 'path' => "release-assets-staging/#{rid}" } } +
  [{ 'name' => 'nupkg', 'path' => 'nupkg' }] +
  rids.map { |rid| { 'name' => "release-asset-#{rid}", 'path' => "release-assets-staging/#{rid}" } } +
  [{ 'name' => 'nupkg', 'path' => 'nupkg' }]
)
abort 'unsafe publication artifact selector' unless downloads.map { |step| step.fetch('with').slice('name', 'pattern', 'path') } == expected_downloads
abort 'wrong current/replay download split' unless downloads.take(7).all? { |step| step.fetch('if') == "env.IS_REPLAY != 'true'" } && downloads.drop(7).all? { |step| step.fetch('if') == "env.IS_REPLAY == 'true'" }
abort 'unsafe replay artifact source' unless downloads.drop(7).all? { |step|
  with = step['with'].is_a?(Hash) ? step['with'] : {}
  with['run-id'] == '${{ env.SOURCE_RUN_ID }}' && with['github-token'] == '${{ github.token }}' && with['repository'] == '${{ github.repository }}'
}
# Fail-closed assembly: the flat publish directory must be built from
# the isolated per-artifact staging directories with an explicit
# duplicate-filename refusal — a silent overwrite across artifacts can
# never reach the inventory guard.
release_steps = release.fetch('release').fetch('steps')
assembly = release_steps.find { |step| step['name'] == 'Assemble release-assets from isolated per-artifact downloads' }
assembly_text = assembly && assembly['run'].to_s
abort 'missing fail-closed release-assets assembly step' unless assembly && !assembly.key?('if') && assembly_text&.include?('release-assets-staging') && assembly_text.include?('duplicate release-asset filename across artifacts') && assembly_text.include?('set -euo pipefail')
# The refusal message alone is not the guard: duplicate detection must
# be the filesystem existence check against the destination, with a
# fail-closed exit before the copy. Removing only the message (or the
# check itself) must still abort here.
abort 'missing fail-closed release-assets assembly step' unless begin
  guard_marker = 'if [ -e "$dest" ]; then'
  guard_index = assembly_text&.index(guard_marker)
  # Nil-safe and fail-closed: any missing anchor (or a guard whose
  # closing `fi` cannot be located) aborts the whole check. The closer
  # must be a standalone `fi` line (optional horizontal indentation)
  # after the guard — a plain substring search would otherwise match the
  # `fi` prefix inside the guard's own error text (e.g. `filename`).
  close_match = guard_index &&
    assembly_text.match(/\n[ \t]*fi[ \t]*(?=\n)/, guard_index + guard_marker.length)
  close_index = close_match && close_match.begin(0)
  body = guard_index && close_index ? assembly_text[(guard_index + guard_marker.length)...close_index] : nil
  refusal_index = body && body.index('exit 1')
  copy_index = close_index && assembly_text.index('cp "$file" "$dest"', close_index)
  guard_index && close_index && refusal_index && copy_index
end
checkout_index = release_steps.index { |step| step['uses'].to_s.start_with?('actions/checkout@') }
download_index = release_steps.index { |step| step['uses'].to_s.start_with?('actions/download-artifact@') }
abort 'checkout must precede the artifact downloads (checkout can wipe downloaded artifacts)' unless checkout_index && download_index && checkout_index < download_index
checkout_step = release_steps[checkout_index]
abort 'release checkout must not persist credentials' unless checkout_step.fetch('with').fetch('persist-credentials') == false
abort 'release checkout must be pinned to the workflow revision' unless checkout_step.fetch('with').fetch('ref') == '${{ github.sha }}'
preflight = release_steps.find { |step| step['id'] == 'nuget-preflight' }
abort 'missing unconditional fail-closed NuGet publication preflight' unless preflight && !preflight.key?('if') && !preflight['continue-on-error'] && preflight['run'].to_s.include?('ci/check_nuget_published.py')
verify = release_steps.find { |step| step['id'] == 'verify-target' }
abort 'missing exact EXISTING tag-ref release-target verification (branch/SHA lookups are forbidden)' unless verify && verify['run'].to_s.include?('git/ref/tags/') && !verify['run'].to_s.include?('commits/$RELEASE_TAG')
# Check the GUARD STRUCTURE, not just the error string: the case
# statement must keep an exact allowed `v0.9.0) ;;` branch so the
# wildcard `*)` arm stays fail-closed for every other tag.
guard_text = verify && verify['run'].to_s
abort 'release verifier must fail closed unless the release tag is exactly v0.9.0 (pack check_native_nupkg.py replays the same tag/version identity)' unless guard_text&.include?('release tag must be exactly v0.9.0')
abort 'release verifier must keep an exact allowed `v0.9.0) ;;` case branch (a wildcard-accepted tag bypasses the exact tag guard)' unless guard_text&.include?('v0.9.0) ;;')
gh_release = release_steps.find { |step| step['uses'].to_s.start_with?('softprops/action-gh-release@') }
abort 'GitHub Release write must be gated on dry-run' unless gh_release && gh_release['if'].to_s.include?("inputs.dry-run != 'true'")
# OIDC login must carry BOTH gates: dry-run validation never logs in,
# and an already-identical replay (preflight verdict `identical`) must
# not request an OIDC token at all.
nuget_login = release_steps.find { |step| step['uses'].to_s.start_with?('NuGet/login@') }
abort 'NuGet OIDC login must be gated on both dry-run and the not-published preflight verdict' unless nuget_login && nuget_login['if'].to_s.include?("inputs.dry-run != 'true'") && nuget_login['if'].to_s.include?("steps.nuget-preflight.outputs.verdict == 'not-published'")
abort 'target_commitish must be the validated tag commit, never github.sha' unless gh_release.fetch('with').fetch('target_commitish') == '${{ steps.verify-target.outputs.tag_commit }}'
abort 'release job must NOT be skipped by dry-run (validate-only replay path)' if release.fetch('release')['if'].to_s.include?('inputs.dry-run')
producer = release.fetch('pack')
abort 'production NuGet pack differs from CI' unless producer.fetch('uses') == pack_path && producer.fetch('with').fetch('source-ref') == '${{ github.sha }}'
pack_workflow = YAML.load_file(pack_path)
pack_contract = pack_workflow['on'] || pack_workflow[true]
abort 'missing NuGet exact-source contract' unless pack_contract.fetch('workflow_call').fetch('inputs').fetch('source-ref').fetch('required')
pack_steps = pack_workflow.fetch('jobs').fetch('pack').fetch('steps')
pack_downloads = pack_steps.select { |step| step['uses'].to_s.start_with?('actions/download-artifact@') }
abort 'unsafe NuGet native artifact selector' unless pack_downloads.map { |step| step.fetch('with').slice('name', 'pattern') } == [{'pattern' => 'runtimes-*'}]
['Stage reviewed licensing overlay without API or framework changes', 'Verify NuGet container and overlay guards', 'Lay out exact RID native and notice files', 'Pack both original managed frameworks', 'Verify actual native-bearing NuGet and source identity'].each do |name|
  step = pack_steps.find { |item| item['name'] == name }
  abort "missing mandatory NuGet gate: #{name}" unless step && !step.key?('if') && !step['continue-on-error']
end
nupkg = pack_steps.find { |step| step['uses'].to_s.start_with?('actions/upload-artifact@') && step.fetch('with').fetch('name') == 'nupkg' }
abort 'unsafe NuGet distribution artifact' unless nupkg && nupkg.fetch('with').fetch('path') == 'artifacts/*.nupkg'
# Packer identity evidence: the check_native_nupkg.py JSON (with the
# packer-computed package_sha256, package name, schema_version and
# source_ref) must be uploaded as a distinct fail-closed artifact so
# every consumer RID can compare its downloaded archive against the
# PACKER digest, not a locally recomputed one.
pack_uploads = pack_steps.select { |step| step['uses'].to_s.start_with?('actions/upload-artifact@') }
identity = pack_uploads.find { |step| step.fetch('with').fetch('name') == 'nuget-package-identity' }
abort 'missing packer nuget-package-identity evidence upload (consumers could otherwise trust a locally recomputed digest)' unless identity && !identity.key?('if') && !identity['continue-on-error'] && identity.fetch('with').fetch('path') == '${{ runner.temp }}/nuget-notice-verification.json' && identity.fetch('with').fetch('if-no-files-found') == 'error'
steps = job.fetch('steps')
['Prepare locked native notice resource', 'Verify embedded resource and write distribution sidecars', 'Run dotnet tests on matching target architecture', 'Stage exact RID native and notice payloads'].each do |name|
  step = steps.find { |item| item['name'] == name }
  abort "missing mandatory native gate: #{name}" unless step && !step.key?('if') && !step['continue-on-error']
end
uploads = steps.select { |step| step['uses'].to_s.start_with?('actions/upload-artifact@') }
raw = uploads.find { |step| step.fetch('with').fetch('name').start_with?('release-asset-') }
rid = uploads.find { |step| step.fetch('with').fetch('name').start_with?('runtimes-') }
abort 'missing raw notice sidecars' unless raw && raw.fetch('with').fetch('path').include?('.NOTICE.json') && raw.fetch('with').fetch('path').include?('.NOTICE.manifest.json')
abort 'missing RID notice payloads' unless rid && rid.fetch('with').fetch('path') == 'stage/runtimes/'
puts 'C# native source, RID notice layout, runtime and publication contracts verified'
