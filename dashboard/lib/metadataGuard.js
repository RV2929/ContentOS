'use strict';

const METADATA_GUARD_VERSION = 1;

function clipBlockedForMetadataReview(entry) {
  if (!entry || entry.status !== 'pending') return false;
  if (entry.hookNeedsReview) return true;
  if (entry.videoId || entry.ytDoneAt) return false;
  if (!entry.metadataReviewedAt) return true;
  if (Number(entry.metadataGuardVersion || 0) < METADATA_GUARD_VERSION) return true;
  return false;
}

module.exports = {
  METADATA_GUARD_VERSION,
  clipBlockedForMetadataReview,
};
