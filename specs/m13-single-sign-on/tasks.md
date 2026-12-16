# M13: Single sign-on for people - Tasks

One or more commits per task, each pushed. Tick a task in the commit that
completes it.

- [x] **M13-T01** Data layer: migration 0008 (links, enrolment codes,
      sign-in attempts, `web_sessions` rebuilt for either kind of
      session) and `auth/identities.py` (M13-REQ-04a, M13-REQ-04d,
      M13-REQ-05a, M13-REQ-06a)
- [x] **M13-T02** The fake provider and `auth/oidc.py`: settings,
      discovery, the key set cache, code redemption, token validation;
      the `PyJWT[crypto]` pin (M13-REQ-01, M13-REQ-03, M13-REQ-07b,
      M13-REQ-08a)
- [x] **M13-T03** Operations and command line: `principals enrol`,
      `principals unlink`, links in `principals list`, agents refused
      (M13-REQ-04e, M13-REQ-05a, M13-REQ-05d, M13-REQ-05e)
- [x] **M13-T04** Dashboard: the sign-in page in either mode, start,
      callback, continue page, enrolment form, key sign-in refused under
      single sign-on, sessions bound to a link (M13-REQ-02, M13-REQ-04b,
      M13-REQ-05b, M13-REQ-05c, M13-REQ-06, M13-REQ-07a)
- [x] **M13-T05** ADR-0020; the Status lines of ADR-0010 and ADR-0015;
      ADR evidence (M13-REQ-08c)
- [x] **M13-T06** Live check: a Web app registration, a real Microsoft
      sign-in through enrolment to an approval, `docs/sso-live-run.md`
      (M13-REQ-08b). Run through enrolment; the approval was not, see
      `results.md`
- [x] **M13-T07** Docs: deployment guide, user guide, architecture,
      README, traceability (M13-REQ-08c)
