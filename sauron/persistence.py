"""Aanhoudende warmte over frames onthouden: dezelfde cel, dezelfde bron.

Waarom dit bestaat
------------------
De detectie keek per frame naar "warmer dan de omgeving + X graden". Als de
drone achteruit vliegt zakt een vlam in absolute waarde: de vlam vult een
steeds kleiner deel van een pixel en de sensor middelt hem met koude grond.
In vlucht 12 nov 12:36 ("Binnen Lab 2") bleef één bron 80 van de 122 s in
beeld staan zonder één hotspot in de lijst, omdat de heetste cel onder
ambient + 12 C bleef.

De oplossing is niet "de drempel nog lager": dan wordt elk warm voorwerp een
brand. Het onderscheid zit in TIJD. Ruis en reflecties verspringen van cel
naar cel en van frame naar frame; een brand blijft op dezelfde cellen warm.
Dit object houdt daarom per cel een vervallende score bij:

    score = decay * score + (1 - decay) * opwarmte

waarbij `opwarmte` 0..1 is: hoeveel warmer deze cel is dan de mediaan van
het frame, in stappen van `candidate_delta_c`. Een cel die zes frames
achter elkaar +8 C is, komt op ~0,6; een cel die maar af en toe boven de
vloer uitkomt blijft daar ver onder.

Deze module is de enige state in laag 1. `pipeline.detect_event` blijft
staatloos: de server geeft het resultaat van `observe()` mee als invoer.
"""

from . import thermal
from .config import DEFAULT, Config


class HeatMemory:
    """Vervallend geheugen van "welke cellen zijn al even warm"."""

    def __init__(self, cfg=DEFAULT):
        if not isinstance(cfg, Config):
            raise TypeError("cfg moet een Config zijn")
        self.cfg = cfg
        self.reset()

    def reset(self):
        """Nieuwe vlucht: geen geschiedenis van de vorige bron meer."""
        self._score = {}
        self._last = None

    def observe(self, frame, cfg=None):
        """Werk het geheugen bij met één frame; geef {celindex: score} terug.

        Een identiek frame telt niet mee: een vastgelopen sensor (vier keer
        hetzelfde frame per seconde) mag geen aanhoudende bron veinzen.
        """
        cfg = self.cfg if cfg is None else cfg
        waarden = thermal.validated_values(frame)
        if waarden == self._last:
            return self.scores()
        self._last = waarden

        matrix = thermal.to_matrix(waarden)
        ambient = thermal.estimate_ambient(matrix)
        sigma = thermal.frame_sigma(matrix, ambient)
        vloer = cfg.candidate_delta_c

        # Opwarmte per cel die vandaag als uitschieter meetelt: boven de
        # absolute vloer EN boven de ruis van dit frame (z-score). De
        # z-score is wat de filter "relatief met de rest" maakt: op een
        # koude ochtend telt een sprong van 5 C mee, op een ruizige sensor
        # niet.
        huidig = {}
        for y, rij in enumerate(matrix):
            for x, waarde in enumerate(rij):
                sprong = waarde - ambient
                if sprong < vloer:
                    continue
                if sprong / sigma < cfg.candidate_sigma:
                    continue
                huidig[y * cfg.width + x] = min(1.0, sprong / vloer)

        # EMA over alle cellen die we nog bijhouden; cellen die wegzakken
        # vallen er vanzelf uit. Zo kost het geheugen nooit meer dan 768
        # getallen.
        decay = cfg.persist_decay
        nieuw = {}
        for index in set(self._score) | set(huidig):
            score = (self._score.get(index, 0.0) * decay
                     + (1.0 - decay) * huidig.get(index, 0.0))
            if score >= 0.02:
                nieuw[index] = score
        self._score = nieuw
        return self.scores()

    def scores(self):
        """Kopie van de scores (celindex -> 0..1); veilig om weg te geven."""
        return dict(self._score)
