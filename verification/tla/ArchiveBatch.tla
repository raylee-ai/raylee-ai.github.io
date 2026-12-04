---------------------------- MODULE ArchiveBatch ----------------------------
EXTENDS Naturals
CONSTANT ForgetOnFailure
Writers == {"A", "B"}
Pages == 1..2
None == "none"
VARIABLES phase, owner, goal, disk, stable, intent, written, external
vars == <<phase, owner, goal, disk, stable, intent, written, external>>

Init == /\ phase = "idle" /\ owner = None /\ goal = None
        /\ stable \in [Pages -> {"old","absent"}] /\ disk = stable
        /\ intent = 0 /\ written = 0 /\ external = FALSE

Begin(w) == /\ phase = "idle" /\ phase' = "install" /\ owner' = w /\ goal' = w
            /\ UNCHANGED <<disk, stable, intent, written, external>>

Mark == /\ phase = "install" /\ intent = written /\ intent < 2
        /\ intent' = intent + 1 /\ UNCHANGED <<phase, owner, goal, disk, stable, written, external>>

Swap == /\ phase = "install" /\ written < intent
        /\ disk' = [disk EXCEPT ![intent] = goal] /\ written' = intent
        /\ UNCHANGED <<phase, owner, goal, stable, intent, external>>

FlagsCleared == /\ owner' = None /\ goal' = None /\ intent' = 0 /\ written' = 0
Commit == /\ phase = "install" /\ written = 2 /\ \A i \in Pages : disk[i] = goal
          /\ phase' = "idle" /\ stable' = disk /\ FlagsCleared /\ UNCHANGED <<disk, external>>

Interrupt == /\ phase \in {"install","recover"} /\ phase' = "pending" /\ owner' = None
             /\ UNCHANGED <<goal, disk, stable, intent, written, external>>
Fail == /\ phase = "install" /\ ~external
        /\ IF ForgetOnFailure THEN phase' = "idle" /\ FlagsCleared
               ELSE phase' = "recover" /\ UNCHANGED <<owner, goal, intent, written>>
        /\ UNCHANGED <<disk, stable, external>>
Resume(w) == /\ phase = "pending" /\ phase' = "recover" /\ owner' = w
             /\ UNCHANGED <<goal, disk, stable, intent, written, external>>

\* A non-participating editor changes the first installed page.
OtherEditor == /\ phase \in {"install","pending","recover"} /\ written >= 1 /\ ~external
               /\ disk' = [disk EXCEPT ![1] = "other"] /\ external' = TRUE
               /\ UNCHANGED <<phase, owner, goal, stable, intent, written>>
Conflict == /\ phase \in {"install", "recover"} /\ external
            /\ phase' = "blocked" /\ owner' = None
            /\ UNCHANGED <<goal, disk, stable, intent, written, external>>
OperatorRestores == /\ phase = "blocked" /\ external
                    /\ disk' = [disk EXCEPT ![1] = stable[1]] /\ external' = FALSE
                    /\ phase' = "pending" /\ UNCHANGED <<owner, goal, stable, intent, written>>
UndoLast == /\ phase = "recover" /\ intent > 0 /\ (~external \/ intent > 1)
            /\ disk' = [disk EXCEPT ![intent] = stable[intent]]
            /\ written' = IF written = intent THEN written - 1 ELSE written
            /\ intent' = intent - 1 /\ UNCHANGED <<phase, owner, goal, stable, external>>
RolledBack == /\ phase = "recover" /\ intent = 0 /\ ~external
              /\ phase' = "idle" /\ FlagsCleared /\ UNCHANGED <<stable, disk, external>>

Next == (\E w \in Writers : Begin(w) \/ Resume(w)) \/ Mark \/ Swap \/ Commit \/ Fail
        \/ Interrupt \/ OtherEditor \/ Conflict \/ OperatorRestores \/ UndoLast \/ RolledBack
CoherentAtRest == phase = "idle" => disk = stable
ProtectedConflict == external => disk[1] = "other"
WriterScope == (owner \in Writers) = (phase \in {"install", "recover"})
IntentBeforeReplace == written <= intent /\ intent <= 2
=============================================================================
