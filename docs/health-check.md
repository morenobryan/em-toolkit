# Team health check

The dashboard's "Culture", "Developer experience" and "Wellbeing" tiles use a health check that the team rates in a retro. It is adapted from the Spotify squad health check. It is a conversation tool, not a validated survey: use the ratings as the team's own view and a prompt for discussion, never as a score for any person.

## The nine topics

Each topic is rated green (awesome), yellow (some problems) or red (crappy), plus a trend arrow (up, flat or down) against the last check.

| Topic | Awesome | Crappy |
| --- | --- | --- |
| Easy to release | Releasing is simple, safe, lightweight and nearly invisible. | Releasing is risky, painful, lots of manual work and takes forever. |
| Health of codebase | We are proud of our code: clean, easy to read, good test coverage. | Our code is a mess: technical debt is slowing us down. |
| Suitable process | Our way of working fits us perfectly. | Our way of working is a bad fit and gets in our way. |
| Fun | We love going to work and have great fun working together. | Boring: most days feel like a drag. |
| Sustainable pace | We keep a pace we can sustain for a long time. | We are in constant overload and it is wearing us down. |
| Teamwork | We are a strong, supportive team that works well together. | We are a group of individuals and rarely help each other. |
| Support | We always get the support and resources we need. | We are blocked by missing help, tools or answers. |
| Mission | We know why we are here and are excited about it. | We have no idea why we are here, or we do not care. |
| Pawns or players | We control our own destiny and decide how we work. | We are pawns: others make the decisions for us. |

## How to run it

- Once a month, in every second retro.
- The team rates each topic together and reaches a consensus. Do not average individual votes and do not record who said what.
- For each topic, agree a rating (green, yellow or red) and a trend arrow (up, flat or down) against the last check.
- Note one short reason per topic in the team's own words.
- Bryan puts the agreed ratings in the retro notes or on the retro board. The `em-capture` skill records them from there. A topic the team did not rate that month is not recorded, and the dashboard shows it as grey once the last rating is more than 45 days old.
