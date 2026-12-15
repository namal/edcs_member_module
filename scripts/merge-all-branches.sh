#!/usr/bin/env bash
set -euo pipefail

# Usage: bash scripts/merge-all-branches.sh [branch-to-skip ...]
# Example: bash scripts/merge-all-branches.sh Shashinika
cd "$(git rev-parse --show-toplevel)"

current_branch=$(git symbolic-ref --quiet --short HEAD) || {
    echo 'Check out a branch before running this script.' >&2
    exit 1
}

if [[ -n "$(git status --porcelain=v1 --untracked-files=no)" ]]; then
    echo 'Commit or stash tracked changes before merging.' >&2
    exit 1
fi

for state in MERGE_HEAD CHERRY_PICK_HEAD REVERT_HEAD rebase-merge rebase-apply; do
    if [[ -e "$(git rev-parse --git-path "$state")" ]]; then
        echo "Finish the existing Git operation ($state) before merging." >&2
        exit 1
    fi
done

git fetch --prune origin
remote_refs=$(git for-each-ref --sort=refname --format='%(refname) %(symref)' refs/remotes/origin/)
branches=()

while read -r ref symbolic_target; do
    [[ -n "$ref" && -z "$symbolic_target" ]] || continue
    branch=${ref#refs/remotes/}
    case "$branch" in
        origin/HEAD|origin/main|origin/backup-before-merge|"origin/$current_branch")
            continue
            ;;
    esac

    skip=false
    for excluded in "$@"; do
        if [[ "$branch" == "origin/${excluded#origin/}" ]]; then
            skip=true
            break
        fi
    done
    if [[ "$skip" == true ]]; then
        echo "Skipping $branch (requested)"
        continue
    fi

    if git merge-base --is-ancestor "$ref" HEAD; then
        echo "Already merged: $branch"
        continue
    fi

    if [[ -z "$(git ls-tree --name-only "$ref")" ]]; then
        echo "Stopped: $branch has an empty tree and would remove application files." >&2
        echo "Review it, or rerun with '${branch#origin/}' as a branch to skip." >&2
        exit 1
    fi
    branches+=("$ref")
done <<< "$remote_refs"

if [[ ${#branches[@]} -eq 0 ]]; then
    echo "No remaining branches to merge into $current_branch."
    exit 0
fi

start_commit=$(git rev-parse --short=12 HEAD)
backup_base="backup-before-merge-${current_branch//\//-}-$start_commit"
backup=$backup_base
suffix=1
while git show-ref --verify --quiet "refs/heads/$backup"; do
    backup="$backup_base-$suffix"
    suffix=$((suffix + 1))
done
git branch "$backup" HEAD
echo "Backup created: $backup"

for ref in "${branches[@]}"; do
    echo "Merging ${ref#refs/remotes/} into $current_branch"
    if ! git merge --no-edit "$ref"; then
        echo "Merge failed in ${ref#refs/remotes/}; remaining merges stopped." >&2
        echo 'Resolve conflicts and run git merge --continue, or run git merge --abort.' >&2
        echo "Backup retained: $backup" >&2
        exit 1
    fi
done

echo "All selected origin branches merged into $current_branch. Backup: $backup"
