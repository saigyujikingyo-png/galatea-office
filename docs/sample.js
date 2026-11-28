"use strict";
const officeSample = {
  "checks": {
    "unconfirmed_does_not_wake": true,
    "inflight_rebased": true,
    "correction_links_original": true,
    "both_desks_received": true,
    "addressed_outputs_only": true,
    "reopen_delivers_pending_promise": true
  },
  "office_answer_checks": {
    "sales_after_inflight_update": true,
    "sales_correction": true,
    "after_restart": true
  },
  "inflight_attempts": [
    {
      "state": "obsolete"
    },
    {
      "state": "published"
    }
  ],
  "sales_messages": [
    {
      "id": 1,
      "owner": "sales",
      "text": "2026-12-07|18",
      "replaces": null,
      "evidence": [
        5,
        1
      ]
    },
    {
      "id": 2,
      "owner": "sales",
      "text": "2026-12-11|18",
      "replaces": 1,
      "evidence": [
        6,
        1
      ]
    }
  ],
  "after_reopen": [
    {
      "id": 4,
      "owner": "sales",
      "text": "2026-12-15|25",
      "replaces": null,
      "evidence": [
        8,
        7
      ]
    }
  ]
};
