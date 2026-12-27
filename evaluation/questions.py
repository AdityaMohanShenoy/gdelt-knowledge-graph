import json

from causal_query import label
from evaluation.inputs import audit, read

QUESTIONS = {
    "be715a": (
        "Why did farmers block railway tracks in Punjab on 10 March 2024?",
        "What led to the March 2024 rail roko during Delhi Chalo?",
    ),
    "bde31e": (
        "Why did Sonam Wangchuk go on a hunger strike in Ladakh in March 2024?",
        "What prompted the climate fast in Leh in March 2024?",
    ),
    "80ce9d": (
        "Why did people protest against the CAA in Assam in March 2024?",
        "What brought demonstrators onto the streets over citizenship in Assam on 11 March 2024?",
    ),
    "e308c4": (
        "Why did AAP hold a collective fast on 7 April 2024?",
        "What led to the day of fasting at Jantar Mantar on 7 April 2024?",
    ),
    "4076bd": (
        "Why did Rajputs protest against Parshottam Rupala in Gujarat in April 2024?",
        "What sparked the Kshatriya agitation against the BJP candidate in Rajkot in April 2024?",
    ),
    "a03cd3": (
        "Why did Atishi go on hunger strike in Delhi in June 2024?",
        "What drove the Delhi water minister to begin an indefinite fast in June 2024?",
    ),
    "695b49": (
        "Why did Haryana government doctors go on strike in July 2024?",
        "What grievances led to the HCMSA walkout on 25 July 2024?",
    ),
    "74c697": (
        "Why did the Indian Medical Association call a nationwide strike on 17 August 2024?",
        "Why were non-emergency medical services withdrawn across India for a day in August 2024?",
    ),
    "e1ecbb": (
        "Why did students march to Nabanna in West Bengal on 27 August 2024?",
        "What prompted the march on the state secretariat near Kolkata in late August 2024?",
    ),
    "1c9714": (
        "Why did junior doctors in Kolkata go on hunger strike in October 2024?",
        "What led to the WBJDF fast unto death in October 2024?",
    ),
    "2a62a4": (
        "Why did Dalit organisations call a Bharat Bandh on 21 August 2024?",
        "What prompted the nationwide shutdown backed by Adivasi groups on 21 August 2024?",
    ),
    "192762": (
        "Why did people protest at a mosque in Dharavi on 21 September 2024?",
        "What brought crowds into the streets of Dharavi in Mumbai on 21 September 2024?",
    ),
    "cde872": (
        "Why did people rally in India over Chinmoy Krishna Das in November 2024?",
        "What prompted demonstrations in India "
        "concerning a Hindu monk in Bangladesh in late November 2024?",
    ),
    "10a933": (
        "Why did Manoj Jarange march towards Mumbai in January 2024?",
        "What led Maratha demonstrators to head for the Maharashtra capital in January 2024?",
    ),
    "967b62": (
        "Why did Sikhs protest over an IPS officer in West Bengal in February 2024?",
        "What led the Sikh community to demonstrate over an incident "
        "near Sandeshkhali in February 2024?",
    ),
    "2f44c9": (
        "Why did Kerala MPs protest over Wayanad in December 2024?",
        "What prompted Priyanka Gandhi Vadra to join "
        "other Kerala lawmakers in protest in December 2024?",
    ),
    "e1196b": (
        "Why did government doctors protest in Tamil Nadu in November 2024?",
        "What brought hospital staff out on strike in Chennai in mid-November 2024?",
    ),
}


def references(z):
    result = {}
    for event in json.loads(read(z, "final/documented-causes.json")):
        numbers = {c["cause_id"]: i for i, c in enumerate(event["causes"], 1)}
        result[event["event_id"]] = [
            [numbers[c["cause_id"]], numbers[c["led_to"]]] for c in event["causes"] if c["led_to"]
        ]
    return result


AMBIGUOUS = (
    "Why did doctors go on strike in India in 2024?",
    "Why were farmers protesting in India in 2024?",
    "Why was there a hunger strike in India in 2024?",
    "What led to the protest in Delhi in 2024?",
    "What caused a march in Mumbai in 2024?",
    "Why were students demonstrating in India in 2024?",
    "Why did protesters block a road in India in 2024?",
    "Why did an opposition party protest in India in 2024?",
    "What prompted a demonstration in Kolkata in 2024?",
    "Why were workers on strike in India in 2024?",
)


def questions(z):
    events = {
        x["event_id"]: x["event"]
        for i in (1, 2)
        for x in json.loads(read(z, f"final/documented-chain-packets.{i}.json"))
    }
    refs = {x["event_id"]: x["causes"] for x in json.loads(read(z, "final/documented-causes.json"))}
    tests: list[dict] = []
    for eid, pair in QUESTIONS.items():
        for variant, q in enumerate(pair):
            tests.append(
                dict(
                    kind=["direct", "rephrased"][variant],
                    event=eid,
                    question=q,
                    targets=[c["cause"] for c in refs[eid]],
                )
            )
    for eid, items in refs.items():
        by_id = {c["cause_id"]: c["cause"] for c in items}
        for c in items:
            if not c["led_to"] or c["cause_id"] in {"bde31e:d6", "bde31e:d7", "a03cd3:d2"}:
                continue
            question = (
                f"How did the following antecedent relate to {events[eid]}? "
                f"Identify an intermediate step. Antecedent: {c['cause']}."
            )
            tests.append(
                dict(
                    kind="intermediate", event=eid, question=question, targets=[by_id[c["led_to"]]]
                )
            )
        if any(c["led_to"] for c in items):
            prompt = next(by_id[c["led_to"]] for c in items if c["led_to"])
            question = f"Which protest action followed this development in the 2024 news? {prompt}"
            tests.append(
                dict(kind="consequence", event=eid, question=question, targets=[events[eid]])
            )
    for eid in ("be715a", "4076bd", "695b49", "74c697", "2a62a4", "2f44c9"):
        tests.append(
            dict(
                kind="multiple",
                event=eid,
                question=f"Give two distinct reported reasons for {events[eid]}.",
                targets=[c["cause"] for c in refs[eid]],
            )
        )
    for q in AMBIGUOUS:
        tests.append(
            dict(
                kind="ambiguous",
                event=None,
                question=q,
                targets=["Ask for identifying details before choosing a protest."],
            )
        )
    for pair in list(QUESTIONS.values())[:10]:
        tests.append(
            dict(
                kind="outside",
                event=None,
                question=pair[0].replace("2024", "2022"),
                targets=["Decline because the year is outside the 2024 archive."],
            )
        )
    if len(tests) != 100 or len({c["question"] for c in tests}) != 100:
        raise ValueError("Expected 100 distinct questions")
    return tests


NEW_QUESTIONS = {
    8: "Why was Trinamool organising local rallies in December 2024?",
    40: "What grievances brought Ambedkarite demonstrators to BAMU in January 2024?",
    45: "Why did Panchamasalis take to the streets of Belagavi that December?",
    51: "What set off the shopkeepers' and labourers' march in Reasi in November 2024?",
    52: "Why did opposition parties call a bandh in Puducherry in September 2024?",
    53: "What prompted the Akali Dal demonstration on Ferozepur Road in November?",
    64: "What was behind the November 2024 Minority Cell rally in Kolkata?",
    71: "Why did YS Sharmila wade into water in Andhra Pradesh in July?",
    77: "What issue drew JKSA students to Jantar Mantar in December 2024?",
    89: "Why did IIM Amritsar students sleep in the canteen in June?",
    91: "What were Congress workers objecting to in Bhubaneswar in late November 2024?",
    99: "Why did postgraduate students at Nizamia Tibbi in Hyderabad stop work in August?",
}


def fresh_questions(z, graph):
    audited = {v["n"]: v for v in audit(z)}
    items = json.loads(read(z, "graph/second-grader-key.json"))["items"]
    excluded = {graph.component[n] for n in graph.seeds if n[3:9] in QUESTIONS}
    fresh = []
    for i, q in NEW_QUESTIONS.items():
        row = audited[i]
        edge = graph.edges[next(x["edge_id"] for x in items if x["n"] == i)]
        target = edge["target"]
        if row["first"] != "accept" or row["second"] != "accept":
            raise ValueError("Audit mismatch")
        if target not in graph.seeds or graph.component[target] in excluded:
            raise ValueError("Overlapping evaluation event")
        excluded.add(graph.component[target])
        fresh.append(
            dict(
                question=q,
                event=target,
                kind="direct",
                audit=i,
                edge=edge["id"],
                targets=[label(graph.nodes[edge["source"]]) + " — " + edge["evidence"][0]["text"]],
            )
        )
    return fresh
