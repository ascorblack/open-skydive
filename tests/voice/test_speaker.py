from open_skydive.voice.speaker import split_ready


def test_complete_sentences_are_spoken_while_the_rest_is_written():
    ready, rest = split_ready("Ты говорил про сайт. Ещё хотел поз", final=False, opening=True)

    assert ready == ["Ты говорил про сайт."]
    assert rest == "Ещё хотел поз"


def test_a_long_opening_is_cut_at_a_comma():
    text = "Вчера вечером ты рассказывал про подкаст об играх, который хочешь записать вместе с"
    ready, rest = split_ready(text, final=False, opening=True)

    assert ready == ["Вчера вечером ты рассказывал про подкаст об играх,"]
    assert rest.startswith("который")


def test_a_short_word_is_not_spoken_alone():
    ready, rest = split_ready("Да. Это записано вчера. ", final=False, opening=True)

    assert ready == ["Да. Это записано вчера."]
    assert rest == ""


def test_the_end_of_an_answer_is_spoken_without_a_full_stop():
    assert split_ready("Готово", final=True, opening=True) == (["Готово"], "")
