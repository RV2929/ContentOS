'use strict';

const { normalizeChannel, isTiktokChannel } = require('./schedulerLogic');

const YOUTUBE_CHANNELS = ['podcast', 'minddecoded', 'founders'];
const TOPIC_FIT_VERSION = 1;
const HOLD_SCORE = 2;
const REASSIGN_MIN_SCORE = 4;
const REASSIGN_MARGIN = 3;

const CHANNEL_TOPICS = {
  podcast: {
    positive: [
      'ufc', 'mma', 'boxing', 'boxer', 'fighter', 'fighters', 'fight night',
      'knockout', 'octagon', 'title fight', 'weigh in', 'weigh-in', 'combat sports',
      'kickboxing', 'muay thai', 'wrestler', 'wrestling', 'athlete', 'athletes',
      'discipline', 'rivalry', 'beef', 'callout', 'call out', 'trash talk', 'feud',
      'dana white', 'makhachev', 'adesanya', 'pereira', 'topuria', 'mcgregor',
    ],
    negative: [
      'football', 'soccer', 'premier league', 'nfl', 'quarterback', 'touchdown',
      'taylor sheridan', 'yellowstone', 'navy seal', 'seal team', 'startup',
      'parenting', 'narcissist',
    ],
    stale: [
      'shamrock', 'tito ortiz', 'old school', 'old-school', 'nostalgia',
      'back in the day', 'back in my day',
    ],
  },
  minddecoded: {
    positive: [
      'psychology', 'psychologist', 'relationship', 'relationships', 'manipulation',
      'manipulate', 'manipulative', 'parenting', 'parent', 'parents', 'mindset',
      'narcissist', 'gaslight', 'gaslighting', 'attachment', 'trauma', 'dating',
      'marriage', 'anxiety', 'therapy', 'therapist', 'emotion', 'emotional',
      'toxic', 'boundaries', 'children', 'childhood', 'kids',
    ],
    negative: [
      'ufc', 'mma', 'knockout', 'octagon', 'taylor sheridan', 'navy seal',
      'startup valuation',
    ],
    stale: [],
  },
  founders: {
    positive: [
      'founder', 'founders', 'startup', 'entrepreneur', 'business', 'money',
      'artificial intelligence', 'openai', 'billionaire', 'investor', 'investing',
      'revenue', 'company', 'ceo', 'wealth', 'profit', 'valuation', 'venture',
      'ai model', 'ai company', 'machine learning',
    ],
    negative: [
      'taylor sheridan', 'yellowstone', 'navy seal', 'seal team', 'ufc', 'mma',
      'knockout', 'octagon', 'premier league', 'parenting tips',
    ],
    stale: [],
  },
};

function canonicalYoutubeChannel(channel) {
  const key = normalizeChannel(channel);
  return YOUTUBE_CHANNELS.includes(key) ? key : 'podcast';
}

function clipText(entry = {}) {
  const tags = Array.isArray(entry.topicalHashtags) ? entry.topicalHashtags.join(' ') : '';
  return [
    entry.title,
    entry.hookTitle,
    entry.reason,
    entry.transcriptExcerpt,
    entry.description,
    entry.filename,
    entry.batchId,
    entry.sourceTitle,
    tags,
    String(entry.speakerHashtag || '').replace('#', ' '),
  ].filter(Boolean).join(' ');
}

function countHits(text, phrases) {
  const haystack = ` ${String(text || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ')} `;
  let hits = 0;
  for (const phrase of phrases) {
    const needle = ` ${String(phrase).toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim()} `;
    if (needle.trim() && haystack.includes(needle)) hits += 1;
  }
  return hits;
}

function scoreChannel(text, channel) {
  const key = canonicalYoutubeChannel(channel);
  const topics = CHANNEL_TOPICS[key];
  let positive = countHits(text, topics.positive);
  const negative = countHits(text, topics.negative);
  const stale = countHits(text, topics.stale);
  if (key === 'founders' && /\bai\b/i.test(text || '')) positive += 1;
  return {
    channel: key,
    score: (positive * 2) - (negative * 3) - (stale * 1.5),
    positive,
    negative,
    stale,
  };
}

function decideTopicFit(text, assignedChannel) {
  const assigned = canonicalYoutubeChannel(assignedChannel);
  const scores = {};
  for (const channel of YOUTUBE_CHANNELS) scores[channel] = scoreChannel(text, channel);
  const assignedScore = scores[assigned].score;
  const ranked = [...YOUTUBE_CHANNELS].sort((a, b) => {
    if (scores[b].score !== scores[a].score) return scores[b].score - scores[a].score;
    return Number(b === assigned) - Number(a === assigned);
  });
  const best = ranked[0];
  const bestScore = scores[best].score;
  let action = 'keep';
  let hold = false;
  let reason = 'on-topic or not clearly off-topic';
  let destination = assigned;

  if (best !== assigned && bestScore >= REASSIGN_MIN_SCORE && bestScore >= assignedScore + REASSIGN_MARGIN) {
    action = 'reassign';
    destination = best;
    reason = `fits ${best} better than ${assigned}`;
  } else if (assignedScore < HOLD_SCORE && scores[assigned].negative >= 1) {
    action = 'hold';
    hold = true;
    reason = `clearly off-topic for ${assigned}`;
  }

  let postingScore = action === 'reassign' ? bestScore : assignedScore;
  if (action === 'keep' && scores[assigned].stale) {
    postingScore -= 1.5 * scores[assigned].stale;
  }

  return {
    assignedChannel: assigned,
    channel: destination,
    action,
    hold,
    reason,
    score: postingScore,
    assignedScore,
    bestChannel: best,
    bestScore,
    scores: Object.fromEntries(YOUTUBE_CHANNELS.map((channel) => [channel, scores[channel].score])),
    version: TOPIC_FIT_VERSION,
  };
}

function clipBlockedForTopicFit(entry) {
  if (!entry || entry.status !== 'pending') return false;
  if (isTiktokChannel(entry.channel)) return false;
  if (entry.topicFitHold) return true;
  return false;
}

function postingScore(entry) {
  if (entry && Number.isFinite(Number(entry.topicFitScore))) return Number(entry.topicFitScore);
  if (!entry) return 0.4;
  return decideTopicFit(clipText(entry), entry.channel).score;
}

function healthTopicFitPayload(schedule) {
  const channels = {};
  for (const channel of YOUTUBE_CHANNELS) {
    channels[channel] = {
      pending: 0,
      onTopic: 0,
      held: 0,
      reassigned: 0,
      unscored: 0,
      missingDescription: 0,
    };
  }
  for (const [filename, entry] of Object.entries(schedule || {})) {
    if (!entry || entry.status !== 'pending' || isTiktokChannel(entry.channel)) continue;
    const channel = canonicalYoutubeChannel(entry.channel);
    const bucket = channels[channel];
    bucket.pending += 1;
    if (entry.topicFitVersion !== TOPIC_FIT_VERSION && entry.topicFitScore == null) bucket.unscored += 1;
    if (entry.topicFitHold) bucket.held += 1;
    else bucket.onTopic += 1;
    if (entry.topicFitReassignedFrom) bucket.reassigned += 1;
    const body = String(entry.description || '')
      .replace(/Follow @[A-Za-z0-9_]+ for daily clips/ig, '')
      .replace(/#\w+/g, ' ')
      .replace(/[^A-Za-z]+/g, '');
    if (body.length < 24) bucket.missingDescription += 1;
    void filename;
  }
  return { topicFit: { version: TOPIC_FIT_VERSION, channels } };
}

module.exports = {
  YOUTUBE_CHANNELS,
  TOPIC_FIT_VERSION,
  clipText,
  scoreChannel,
  decideTopicFit,
  clipBlockedForTopicFit,
  postingScore,
  healthTopicFitPayload,
};
