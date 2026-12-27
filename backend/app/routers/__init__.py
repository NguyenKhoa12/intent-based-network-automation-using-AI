from . import (ai, alerts, approvals, assurance, audit, auth, backups, branches, branding, chats, control, devices, health, intents, ipam,
               lab, live, networks, nlu, onboarding, revisions, sdwan, sites, system, users)

ROUTERS = [m.router for m in (auth, users, branding, alerts, backups, ipam, devices, onboarding, branches, system, assurance, networks,
                              sites, live, control, lab, health, intents, chats, approvals, revisions, audit, sdwan, nlu, ai)]
