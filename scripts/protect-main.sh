#!/usr/bin/env bash
# One-time GitHub setup for `main` (TASKS.md D5). Needs `gh` logged in as a repo admin.
#
#   scripts/protect-main.sh            show what would change (changes nothing)
#   scripts/protect-main.sh --apply    do it
#
# Result:
#   - main only changes through a pull request with 1 approval and a green "ci-ok" check
#   - no force pushes, no deleting main (that includes admins)
#   - CI's tag-bump job can still push: it uses its own deploy key, the only thing allowed to bypass the rules
#
# Why a deploy key? A workflow's GITHUB_TOKEN can't be put on the bypass list of a personal repository, and a pull
# request opened with it doesn't trigger CI, so the required check would never report.
# Undo: delete the ruleset and the deploy key in the repository settings, and the secret GITOPS_DEPLOY_KEY.
set -euo pipefail

RULESET=protect-main
KEY_TITLE=gitops-bump
SECRET=GITOPS_DEPLOY_KEY
GITHUB_ACTIONS_APP=15368  # only a "ci-ok" reported by GitHub Actions counts

REPO=$(gh repo view --json nameWithOwner --jq .nameWithOwner)
[ "$(gh api "repos/$REPO" --jq .permissions.admin)" = true ] || { echo "You are not an admin of $REPO"; exit 1; }

# Requiring a check that main's workflow doesn't have would block every pull request forever.
if ! gh api "repos/$REPO/contents/.github/workflows/ci.yml?ref=main" --jq .content | base64 -d | grep -q '^  ci-ok:'; then
  echo "main's ci.yml has no ci-ok job yet. Merge that first, then run this."
  exit 1
fi

ruleset() {
  cat <<JSON
{
  "name": "$RULESET", "target": "branch", "enforcement": "active",
  "conditions": { "ref_name": { "include": ["~DEFAULT_BRANCH"], "exclude": [] } },
  "bypass_actors": [ { "actor_type": "DeployKey", "bypass_mode": "always" } ],
  "rules": [
    { "type": "deletion" },
    { "type": "non_fast_forward" },
    { "type": "pull_request", "parameters": {
        "required_approving_review_count": 1, "dismiss_stale_reviews_on_push": true,
        "require_code_owner_review": false, "require_last_push_approval": false,
        "required_review_thread_resolution": false } },
    { "type": "required_status_checks", "parameters": {
        "strict_required_status_checks_policy": false,
        "required_status_checks": [ { "context": "ci-ok", "integration_id": $GITHUB_ACTIONS_APP } ] } }
  ]
}
JSON
}

existing_ruleset=$(gh api "repos/$REPO/rulesets" --jq ".[] | select(.name == \"$RULESET\") | .id")
existing_key=$(gh api "repos/$REPO/keys" --jq ".[] | select(.title == \"$KEY_TITLE\") | .id")
existing_secret=$(gh api "repos/$REPO/actions/secrets" --jq ".secrets[] | select(.name == \"$SECRET\") | .name")

echo "Repository : $REPO"
echo "Deploy key : ${existing_key:+exists}${existing_key:-will be created} ($KEY_TITLE, write access)"
echo "Secret     : ${existing_secret:+exists}${existing_secret:-will be created} ($SECRET)"
echo "Ruleset    : ${existing_ruleset:+will be updated}${existing_ruleset:-will be created} ($RULESET)"

if [ "${1:-}" != --apply ]; then
  ruleset | jq .
  echo "Nothing was changed. Run again with --apply."
  exit 0
fi

if [ -z "$existing_key" ] || [ -z "$existing_secret" ]; then
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  ssh-keygen -q -t ed25519 -N "" -C "$KEY_TITLE" -f "$tmp/key"
  # Both halves are replaced together, so they always match.
  if [ -n "$existing_key" ]; then gh api -X DELETE "repos/$REPO/keys/$existing_key"; fi
  gh repo deploy-key add "$tmp/key.pub" -R "$REPO" --title "$KEY_TITLE" --allow-write
  gh secret set "$SECRET" -R "$REPO" < "$tmp/key"
fi

if [ -n "$existing_ruleset" ]; then
  ruleset | gh api -X PUT "repos/$REPO/rulesets/$existing_ruleset" --input - --jq '"Updated ruleset \(.id)"'
else
  ruleset | gh api -X POST "repos/$REPO/rulesets" --input - --jq '"Created ruleset \(.id)"'
fi
echo "Done. Check it: https://github.com/$REPO/settings/rules"
