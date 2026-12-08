class SeoulUnavailable(Exception):
    """서울 열린데이터 API가 쓸 수 있는 응답을 주지 않음(오류 코드, 타임아웃, 형식 오류). 메시지에 키를 넣지 않는다."""
