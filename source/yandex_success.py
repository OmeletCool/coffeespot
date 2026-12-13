"""Метрики популярности кофеен по Yandex Geo Reviews Dataset 2023.

Источник: Yandex Geo Reviews Dataset 2023, лицензия MIT,
https://github.com/yandex/geo-reviews-dataset-2023; файл
data/raw/geo-reviews-2023.parquet (зеркало Hugging Face
d0rj/geo-reviews-dataset-2023, схема полей совпадает с официальной).

Модуль содержит отбор Москвы и кофеен по адресам и рубрикам, отчёты
разведки датасета и расчёт показателей популярности организаций.
Показатели — прокси пользовательского внимания и удовлетворённости,
а НЕ прибыль и не выручка организации.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable

import pandas as pd


ROOT = Path(__file__).resolve().parent.parent
INPUT_FILE = ROOT / "data" / "raw" / "geo-reviews-2023.parquet"
REPORT_DIR = ROOT / "data" / "reports"

# Уровни надёжности сопоставления организации с объектом OSM.
# Автоматическому анализу по умолчанию подлежат только exact и high.
MATCH_EXACT = "exact"
MATCH_HIGH = "high"
MATCH_MEDIUM = "medium"
MATCH_LOW = "low"
MATCH_UNMATCHED = "unmatched"

TRUSTED_MATCH_LEVELS = (MATCH_EXACT, MATCH_HIGH)
ALL_MATCH_LEVELS = (
    MATCH_EXACT,
    MATCH_HIGH,
    MATCH_MEDIUM,
    MATCH_LOW,
    MATCH_UNMATCHED,
)


@dataclass(frozen=True)
class SuccessMetrics:
    """Показатели популярности одной организации.

    Attributes:
        org_key: Нормализованный ключ организации внутри источника.
        name: Название организации.
        address: Адрес в исходном виде.
        review_count: Количество отзывов.
        mean_rating: Средняя оценка по отзывам (прокси рейтинга).
        median_rating: Медиана оценок.
        min_rating: Минимальная оценка.
        max_rating: Максимальная оценка.
        share_ge4: Доля оценок 4 и выше.
        share_le2: Доля оценок 2 и ниже.
        rating_hist: Распределение оценок {оценка: количество}.
        source_id: Идентификатор источника данных.
        source_license: Лицензия источника.
    """

    org_key: str
    name: str
    address: str
    review_count: int
    mean_rating: float | None
    median_rating: float | None = None
    min_rating: int | None = None
    max_rating: int | None = None
    share_ge4: float | None = None
    share_le2: float | None = None
    rating_hist: dict[int, int] = field(default_factory=dict)
    source_id: str = ""
    source_license: str = ""

    def is_trustworthy(self, min_reviews: int = 3) -> bool:
        """Достаточно ли отзывов для содержательной оценки.

        Организация с одним отзывом даёт средний рейтинг, который
        почти не несёт информации о популярности.
        """
        return self.review_count >= min_reviews


@runtime_checkable
class SuccessDataSource(Protocol):
    """Интерфейс источника метрики популярности.

    Реализации обязаны:
    - не изменять исходные данные;
    - сохранять сведения об источнике и лицензии;
    - возвращать показатели как прокси, не как прибыль.
    """

    @property
    def source_id(self) -> str:
        """Короткий идентификатор источника, например 'yandex_reviews_2023'."""
        ...

    @property
    def source_license(self) -> str:
        """Лицензия источника, например 'MIT'."""
        ...

    def load(self) -> list[SuccessMetrics]:
        """Возвращает показатели по всем организациям источника."""
        ...

    def describe(self) -> dict[str, str]:
        """Возвращает сведения об источнике и атрибуции."""
        ...
# Маркеры Москвы и Московской области.
# Область проверяется первой: адрес вида «Московская область, Химки»
# не должен попадать в выборку по слову «Москва».
REGION_PATTERN = re.compile(
    r"московск\w*\s+обл|московская\s+обл|обл\.?\s*московск",
    re.IGNORECASE,
)

MOSCOW_CITY_PATTERN = re.compile(
    r"(?:^|[^а-яё])г\.?\s*москва|(?:^|[^а-яё])москва(?:[^а-яё]|$)",
    re.IGNORECASE,
)

# «Кофе с собой» есть у супермаркетов, пиццерий и АЗС, поэтому как
# единственный сигнал оно не годится. Основные сигналы — «Кофейня»,
# «Кофетерий», «Кофе и чай». «Кофе с собой» учитывается отдельно.
COFFEE_STRONG_PATTERN = re.compile(
    r"кофейн|кофетерий|кофе\s+и\s+чай|coffee",
    re.IGNORECASE,
)

COFFEE_WEAK_PATTERN = re.compile(
    r"кофе\s+с\s+собой",
    re.IGNORECASE,
)

# Рубрики, при которых «Кофе с собой» не делает организацию кофейней.
NON_COFFEE_ANCHOR_PATTERN = re.compile(
    r"супермаркет|магазин продуктов|пиццерия|азс|автозаправ|"
    r"ресторан|бар,?\s*паб|столовая|доставка еды",
    re.IGNORECASE,
)

BAKERY_RUBRIC_PATTERN = re.compile(
    r"пекарн|хлеб|булочн|кондитер|пончиков|bakery",
    re.IGNORECASE,
)

CAFE_RUBRIC_PATTERN = re.compile(
    r"^кафе$|^кафе[,\s]|кофейня|кафе-",
    re.IGNORECASE,
)


def _read_dataset(path: Path) -> pd.DataFrame:
    """Читает Parquet через pyarrow, не изменяя исходный файл."""
    if not path.exists():
        raise FileNotFoundError(f"Файл датасета не найден: {path}")

    print(f"Читаем файл: {path}")
    print(f"Размер файла: {path.stat().st_size / 1048576:.2f} МБ")

    df = pd.read_parquet(path, engine="pyarrow")
    print(f"Прочитано строк: {len(df)}")
    return df


def _describe_structure(df: pd.DataFrame) -> pd.DataFrame:
    """Описывает поля: тип, пропуски, число уникальных значений."""
    return pd.DataFrame({
        "column": df.columns,
        "dtype": [str(df[c].dtype) for c in df.columns],
        "missing_count": [int(df[c].isna().sum()) for c in df.columns],
        "missing_percent": [
            round(float(df[c].isna().mean() * 100), 2) for c in df.columns
        ],
        "unique_count": [int(df[c].nunique(dropna=True)) for c in df.columns],
    })


def _split_rubrics(value: object) -> list[str]:
    """Делит строку рубрик на список по первому найденному разделителю."""
    if not isinstance(value, str) or not value:
        return []
    for sep in (";", ",", "|"):
        if sep in value:
            return [part.strip() for part in value.split(sep) if part.strip()]
    return [value.strip()]


def _normalize_address(address: object) -> str:
    """Нормализует адрес для поиска города."""
    if not isinstance(address, str):
        return ""
    return " ".join(address.lower().replace("ё", "е").split())


def _is_moscow(series: pd.Series) -> pd.Series:
    """Определяет московские записи по адресу.

    Строки с маркером Московской области исключаются, даже если в них
    встречается слово «Москва».
    """
    normalized = series.map(_normalize_address)
    has_region = normalized.str.contains(REGION_PATTERN, regex=True)
    has_city = normalized.str.contains(MOSCOW_CITY_PATTERN, regex=True)
    return has_city & ~has_region


def _rubric_group(rubrics_value: object) -> str:
    """Относит организацию к группе по рубрикам.

    «Кофейня» и «Кофетерий» дают группу coffee всегда.
    «Кофе с собой» считается сигналом только если среди рубрик нет
    явно «не-кофейных» якорей (супермаркет, пиццерия, АЗС и т.п.).
    """
    if not isinstance(rubrics_value, str) or not rubrics_value:
        return "no_rubrics"

    if COFFEE_STRONG_PATTERN.search(rubrics_value):
        return "coffee"

    if COFFEE_WEAK_PATTERN.search(rubrics_value):
        if NON_COFFEE_ANCHOR_PATTERN.search(rubrics_value):
            return "coffee_weak"
        return "coffee"

    if BAKERY_RUBRIC_PATTERN.search(rubrics_value):
        return "bakery"
    if CAFE_RUBRIC_PATTERN.search(rubrics_value):
        return "cafe"
    return "other"
def _report_structure(df: pd.DataFrame) -> pd.DataFrame:
    """Печатает и сохраняет описание структуры датасета."""
    print("\n" + "=" * 60)
    print("1. СТРУКТУРА ДАТАСЕТА")
    print("=" * 60)

    print(f"Количество строк: {len(df)}")
    print(f"Количество столбцов: {len(df.columns)}")
    print(f"Столбцы: {df.columns.tolist()}")

    structure = _describe_structure(df)
    print("\nПоля:")
    print(structure.to_string(index=False))

    structure.to_csv(REPORT_DIR / "yandex_structure.csv", index=False, encoding="utf-8-sig")
    return structure


def _report_examples(df: pd.DataFrame, limit: int = 5) -> None:
    """Печатает примеры записей с обрезкой длинных текстов."""
    print("\n" + "=" * 60)
    print("2. ПРИМЕРЫ ЗАПИСЕЙ")
    print("=" * 60)

    for i, row in df.head(limit).iterrows():
        print(f"\n--- запись {i} ---")
        for column in df.columns:
            value = str(row[column])
            if len(value) > 120:
                value = value[:120] + "..."
            print(f"  {column}: {value}")


def _report_rating(df: pd.DataFrame) -> None:
    """Печатает распределение и диапазон оценок."""
    print("\n" + "=" * 60)
    print("3. ДИАПАЗОН РЕЙТИНГА")
    print("=" * 60)

    if "rating" not in df.columns:
        print("Поле rating отсутствует.")
        return

    print(f"Тип: {df['rating'].dtype}")
    print(f"Минимум: {df['rating'].min()}")
    print(f"Максимум: {df['rating'].max()}")
    print(f"Среднее: {df['rating'].mean():.4f}")
    print(f"Пропусков: {int(df['rating'].isna().sum())}")

    print("\nРаспределение оценок:")
    print(df["rating"].value_counts().sort_index().to_string())

    rating_dist = (
        df["rating"]
        .value_counts()
        .sort_index()
        .rename_axis("rating")
        .reset_index(name="count")
    )
    rating_dist.to_csv(
        REPORT_DIR / "yandex_rating_distribution.csv",
        index=False,
        encoding="utf-8-sig",
    )


def _report_rubrics(df: pd.DataFrame, sample_size: int = 50000) -> None:
    """Определяет разделитель рубрик и печатает частотность."""
    print("\n" + "=" * 60)
    print("4. РАЗБОР ПОЛЯ rubrics")
    print("=" * 60)

    if "rubrics" not in df.columns:
        print("Поле rubrics отсутствует.")
        return

    sample = df["rubrics"].dropna().astype(str).head(sample_size)

    print("\nРазделитель rubrics — кандидаты:")
    for sep in (";", ",", "|", "/", "•"):
        share = sample.str.contains(sep, regex=False).mean() * 100
        print(f"  '{sep}': встречается в {share:.1f}% строк")

    print("\nПримеры значений rubrics:")
    for value in sample[sample.str.contains(";|,|\\|", regex=True)].head(5):
        print(f"  {value}")

    flat = [rubric for items in sample.map(_split_rubrics) for rubric in items]
    top = pd.Series(flat).value_counts().head(30)

    print(f"\nТоп-30 рубрик (выборка {sample_size} строк):")
    print(top.to_string())

    top.rename_axis("rubric").reset_index(name="count").to_csv(
        REPORT_DIR / "yandex_top_rubrics.csv",
        index=False,
        encoding="utf-8-sig",
    )
def _select_moscow(df: pd.DataFrame) -> pd.DataFrame | None:
    """Отбирает московские записи и печатает диагностику."""
    print("\n" + "=" * 60)
    print("5. ОТБОР МОСКВЫ")
    print("=" * 60)

    if "address" not in df.columns:
        print("Поле address отсутствует, отбор по городу невозможен.")
        return None

    mask = _is_moscow(df["address"])
    moscow = df[mask].copy()

    print(f"Всего записей: {len(df)}")
    print(f"Московских записей: {len(moscow)} "
          f"({len(moscow) / len(df) * 100:.2f}%)")
    print(f"Исключено: {len(df) - len(moscow)}")

    region_mask = df["address"].map(
        lambda x: bool(REGION_PATTERN.search(_normalize_address(x)))
    )
    print(f"Записей с маркером Московской области: {int(region_mask.sum())}")

    print("\nПримеры адресов, отобранных как Москва:")
    for value in moscow["address"].head(10).tolist():
        print(f"  {value}")

    print("\nПримеры адресов Московской области (исключены):")
    for value in df.loc[region_mask, "address"].head(5).tolist():
        print(f"  {value}")

    return moscow


def _analyze_coffee(moscow: pd.DataFrame) -> dict:
    """Группирует отзывы по организациям и считает показатели."""
    print("\n" + "=" * 60)
    print("6. КОФЕЙНИ МОСКВЫ")
    print("=" * 60)

    moscow["rubric_group"] = moscow["rubrics"].map(_rubric_group)

    print("\nРаспределение московских записей по группам рубрик:")
    print(moscow["rubric_group"].value_counts().to_string())

    coffee = moscow[moscow["rubric_group"] == "coffee"].copy()

    if coffee.empty:
        print("\nЗаписей с кофейными рубриками не найдено.")
        return {}

    coffee["org_key"] = (
        coffee["name_ru"].fillna("").str.lower().str.replace("ё", "е", regex=False)
        + " | "
        + coffee["address"].fillna("").str.lower().str.replace("ё", "е", regex=False)
    )

    reviews_per_org = coffee.groupby("org_key").size()
    single = int((reviews_per_org == 1).sum())

    print(f"\nОтзывов с кофейными рубриками: {len(coffee)}")
    print(f"Уникальных организаций (name + address): {len(reviews_per_org)}")
    print(f"Отзывов на организацию в среднем: "
          f"{len(coffee) / len(reviews_per_org):.2f}")

    print("\nРаспределение числа отзывов на организацию:")
    print(reviews_per_org.describe().to_string())

    print(f"\nОрганизаций с одним отзывом: {single} "
          f"({single / len(reviews_per_org) * 100:.1f}%)")

    print("\nПримеры организаций:")
    for _, row in coffee.drop_duplicates("org_key").head(15).iterrows():
        print(f"  {row['name_ru']} — {row['address']}")
        print(f"    rubrics: {row['rubrics']}")

    org_stats = coffee.groupby("org_key").agg(
        name_ru=("name_ru", "first"),
        address=("address", "first"),
        rubrics=("rubrics", "first"),
        review_count=("rating", "size"),
        mean_rating=("rating", "mean"),
        min_rating=("rating", "min"),
        max_rating=("rating", "max"),
    ).reset_index()

    org_stats["mean_rating"] = org_stats["mean_rating"].round(3)

    org_stats.to_csv(
        REPORT_DIR / "yandex_coffee_moscow_orgs.csv",
        index=False,
        encoding="utf-8-sig",
    )

    moscow.drop(columns=["org_key"], errors="ignore").to_csv(
        REPORT_DIR / "yandex_moscow_sample.csv",
        index=False,
        encoding="utf-8-sig",
    )

    return {
        "total_reviews": None,  # заполняется в main() по исходному df
        "moscow_reviews": len(moscow),
        "moscow_coffee_reviews": len(coffee),
        "moscow_coffee_orgs": len(reviews_per_org),
        "orgs_with_single_review": single,
        "mean_reviews_per_org": round(len(coffee) / len(reviews_per_org), 2),
    }


SOURCE_ID = "yandex_reviews_2023"
SOURCE_LICENSE = "MIT"


class YandexReviewsSuccessSource:
    """Показатели популярности по отзывам Yandex Geo Reviews 2023.

    Args:
        path: Путь к локальному Parquet-файлу датасета.
        min_reviews: Минимальное число отзывов, при котором организация
            считается пригодной для содержательной оценки.
        moscow_only: Ограничивать выборку организациями Москвы.
    """

    def __init__(
        self,
        path: Path | str | None = None,
        min_reviews: int = 1,
        moscow_only: bool = True,
    ) -> None:
        self.path = Path(path) if path else INPUT_FILE
        self.min_reviews = min_reviews
        self.moscow_only = moscow_only
        self._reviews: pd.DataFrame | None = None

    @property
    def source_id(self) -> str:
        return SOURCE_ID

    @property
    def source_license(self) -> str:
        return SOURCE_LICENSE

    def describe(self) -> dict[str, str]:
        return {
            "source_id": SOURCE_ID,
            "source_name": "Yandex Geo Reviews Dataset 2023",
            "source_license": SOURCE_LICENSE,
            "source_url": "https://github.com/yandex/geo-reviews-dataset-2023",
            "attribution": "Данные отзывов: Yandex Maps, лицензия MIT",
            "metrics_type": "proxy (отзывы и оценки, не прибыль)",
            "data_file": (
                str(self.path.relative_to(ROOT))
                if self.path.is_absolute()
                else str(self.path)
            ),
        }

    def _read(self) -> pd.DataFrame:
        """Читает датасет один раз, исходный файл не изменяется."""
        if self._reviews is None:
            if not self.path.exists():
                raise FileNotFoundError(f"Файл датасета не найден: {self.path}")
            self._reviews = pd.read_parquet(self.path, engine="pyarrow")
        return self._reviews
    def load(self, org_keys: set[str] | None = None) -> list[SuccessMetrics]:
        """Возвращает показатели по организациям.

        Args:
            org_keys: Если задан, ограничивает выборку этими ключами.

        Returns:
            Список SuccessMetrics с рассчитанными показателями.
        """
        reviews = self._read()

        if self.moscow_only:
            reviews = reviews[_is_moscow(reviews["address"])]

        reviews = reviews.copy()

        reviews["org_key"] = (
            reviews["name_ru"].fillna("").str.lower().str.replace("ё", "е", regex=False)
            + " | "
            + reviews["address"].fillna("").str.lower().str.replace("ё", "е", regex=False)
        )

        if org_keys is not None:
            reviews = reviews[reviews["org_key"].isin(org_keys)]

        grouped = reviews.groupby("org_key", dropna=False)

        results: list[SuccessMetrics] = []

        for org_key, frame in grouped:
            ratings = frame["rating"].dropna()
            count = int(len(frame))

            if count < self.min_reviews:
                continue

            total = int(len(ratings))
            hist = (
                ratings.astype(int).value_counts().sort_index().to_dict()
                if total
                else {}
            )

            results.append(SuccessMetrics(
                org_key=str(org_key),
                name=(
                    str(frame["name_ru"].iloc[0])
                    if pd.notna(frame["name_ru"].iloc[0])
                    else ""
                ),
                address=str(frame["address"].iloc[0]),
                review_count=count,
                mean_rating=round(float(ratings.mean()), 4) if total else None,
                median_rating=round(float(ratings.median()), 4) if total else None,
                min_rating=int(ratings.min()) if total else None,
                max_rating=int(ratings.max()) if total else None,
                share_ge4=round(float((ratings >= 4).mean()), 4) if total else None,
                share_le2=round(float((ratings <= 2).mean()), 4) if total else None,
                rating_hist={int(k): int(v) for k, v in hist.items()},
                source_id=SOURCE_ID,
                source_license=SOURCE_LICENSE,
            ))

        return results


def main() -> int:
    """Разведка датасета и отбор московских кофеен с отчётами."""
    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    df = _read_dataset(INPUT_FILE)

    _report_structure(df)
    _report_examples(df)
    _report_rating(df)
    _report_rubrics(df)

    moscow = _select_moscow(df)
    if moscow is None:
        return 0

    summary = _analyze_coffee(moscow)
    if not summary:
        return 0

    summary["total_reviews"] = len(df)
    summary.pop(None, None)

    summary_df = pd.DataFrame([summary])
    summary_df.to_csv(
        REPORT_DIR / "yandex_summary.csv",
        index=False,
        encoding="utf-8-sig",
    )

    print("\n" + "=" * 60)
    print("ИТОГ")
    print("=" * 60)
    print(summary_df.T.to_string(header=False))
    print("\nОтчёты сохранены в data/reports/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
