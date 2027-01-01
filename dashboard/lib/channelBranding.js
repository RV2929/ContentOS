'use strict';

const { normalizeChannel, isTiktokChannel } = require('./schedulerLogic');

const CHANNEL_BRANDING = {
  podcast: {
    displayName: 'Clipperz29',
    handle: '@Clipperz29',
    followLine: 'Follow @Clipperz29 for daily clips',
    instagramHandle: '@clipperz29_',
    instagramFollowLine: 'Follow @clipperz29_ for daily clips',
  },
  minddecoded: {
    displayName: 'MindDecoded29',
    handle: '@MindDecoded29x',
    followLine: 'Follow @MindDecoded29x for daily clips',
    instagramHandle: '@MindDecoded29x',
    instagramFollowLine: 'Follow @MindDecoded29x for daily clips',
  },
  founders: {
    displayName: 'Founders29x',
    handle: '@Founders29x',
    followLine: 'Follow @Founders29x for daily clips',
    instagramHandle: '@Founders29x',
    instagramFollowLine: 'Follow @Founders29x for daily clips',
  },
};

function brandingFor(channel) {
  if (isTiktokChannel(channel) || normalizeChannel(channel) === 'tiktok') {
    return {
      displayName: '@yteditsss_',
      handle: '',
      followLine: '',
      instagramHandle: '',
      instagramFollowLine: '',
    };
  }
  return CHANNEL_BRANDING[normalizeChannel(channel)] || CHANNEL_BRANDING.podcast;
}

function followLineFor(channel) {
  return brandingFor(channel).followLine;
}

function stripFollowLines(text) {
  return String(text || '')
    .replace(/\n*Follow @[A-Za-z0-9_]+ for daily clips\n*/ig, '\n\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

function instagramFollowLineFor(channel) {
  return brandingFor(channel).instagramFollowLine;
}

function watermarkTextFor(channel) {
  return brandingFor(channel).handle;
}

function displayNameFor(channel) {
  return brandingFor(channel).displayName;
}

module.exports = {
  CHANNEL_BRANDING,
  brandingFor,
  followLineFor,
  stripFollowLines,
  instagramFollowLineFor,
  watermarkTextFor,
  displayNameFor,
};
