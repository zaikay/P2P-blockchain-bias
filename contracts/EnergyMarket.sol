// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title EnergyMarket
/// @notice Peer-to-peer local solar energy market with household enrolment, configurable pricing,
///         period-scoped offers, and on-chain daily transparency metrics.
contract EnergyMarket {
    enum Side {
        Buy,
        Sell
    }

    enum DefaultEnrolment {
        OptIn,
        OptOut
    }

    enum PricingMode {
        PairMidpoint,
        Fixed
    }

    struct Offer {
        address household;
        Side side;
        uint256 remainingWh;
        uint256 pricePerWh;
        uint256 period;
    }

    struct DailyStats {
        uint256 enrolledCount;
        uint256 totalHouseholds;
        uint256 enrolledShareBps;
        uint256 avgLocalPricePerWh;
        bool published;
    }

    address public immutable deployer;
    DefaultEnrolment public immutable defaultEnrolment;
    PricingMode public immutable pricingMode;
    uint256 public immutable fixedPricePerWh;
    uint256 public immutable totalHouseholds;

    uint256 public enrolledCount;
    uint256 public lastLocalPricePerWh;
    uint256 public currentDayLocalWh;
    uint256 public currentDayLocalCredits;

    mapping(address => bool) public isHousehold;
    mapping(address => bool) public enrolled;
    mapping(address => uint256) public creditsOf;
    mapping(uint256 => DailyStats) public dailyStats;
    Offer[] public offers;

    event EnrolmentChanged(address indexed household, bool enrolled);
    event OfferSubmitted(
        uint256 indexed offerId,
        uint256 indexed period,
        address indexed household,
        Side side,
        uint256 quantityWh,
        uint256 pricePerWh
    );
    event TradeSettled(
        uint256 indexed sellOfferId,
        uint256 indexed buyOfferId,
        uint256 indexed period,
        address seller,
        address buyer,
        uint256 quantityWh,
        uint256 pricePerWh,
        uint256 totalCredits
    );
    event DailyStatsPublished(
        uint256 indexed day,
        uint256 enrolledCount,
        uint256 totalHouseholds,
        uint256 enrolledShareBps,
        uint256 avgLocalPricePerWh
    );

    constructor(
        address[] memory households,
        uint256 initialCredits,
        DefaultEnrolment _defaultEnrolment,
        PricingMode _pricingMode,
        uint256 _fixedPricePerWh,
        uint256 _initialLocalPricePerWh
    ) {
        require(households.length >= 2, "At least two households are required");
        require(initialCredits > 0, "Initial credits must be positive");
        require(initialCredits <= type(uint256).max / households.length, "Total credits exceed limit");
        require(_initialLocalPricePerWh > 0, "Initial local price must be positive");
        if (_pricingMode == PricingMode.Fixed) {
            require(_fixedPricePerWh > 0, "Fixed price must be positive");
        }

        deployer = msg.sender;
        defaultEnrolment = _defaultEnrolment;
        pricingMode = _pricingMode;
        fixedPricePerWh = _fixedPricePerWh;
        totalHouseholds = households.length;
        lastLocalPricePerWh = _initialLocalPricePerWh;

        bool startEnrolled = (_defaultEnrolment == DefaultEnrolment.OptOut);
        for (uint256 i; i < households.length; ++i) {
            address household = households[i];
            require(household != address(0) && !isHousehold[household], "Invalid or duplicate household");
            isHousehold[household] = true;
            creditsOf[household] = initialCredits;
            if (startEnrolled) {
                enrolled[household] = true;
            }
        }
        enrolledCount = startEnrolled ? households.length : 0;
    }

    function optIn() external {
        require(isHousehold[msg.sender], "Unknown household");
        if (!enrolled[msg.sender]) {
            enrolled[msg.sender] = true;
            ++enrolledCount;
            emit EnrolmentChanged(msg.sender, true);
        }
    }

    function optOut() external {
        require(isHousehold[msg.sender], "Unknown household");
        if (enrolled[msg.sender]) {
            enrolled[msg.sender] = false;
            --enrolledCount;
            emit EnrolmentChanged(msg.sender, false);
        }
    }

    function enrolledShareBps() external view returns (uint256) {
        return (enrolledCount * 10_000) / totalHouseholds;
    }

    function submitOffer(
        uint256 period,
        Side side,
        uint256 quantityWh,
        uint256 pricePerWh
    ) external returns (uint256 offerId) {
        require(isHousehold[msg.sender], "Unknown household");
        require(enrolled[msg.sender], "Household not enrolled");
        require(quantityWh > 0, "Quantity must be positive");
        require(pricePerWh > 0, "Price must be positive");

        if (side == Side.Buy) {
            uint256 effectivePrice = pricingMode == PricingMode.Fixed ? fixedPricePerWh : pricePerWh;
            require(quantityWh <= creditsOf[msg.sender] / effectivePrice, "Insufficient credits");
        }

        offerId = offers.length;
        offers.push(
            Offer({
                household: msg.sender,
                side: side,
                remainingWh: quantityWh,
                pricePerWh: pricePerWh,
                period: period
            })
        );
        emit OfferSubmitted(offerId, period, msg.sender, side, quantityWh, pricePerWh);
    }

    function settle(uint256 sellOfferId, uint256 buyOfferId) external {
        require(sellOfferId < offers.length && buyOfferId < offers.length, "Unknown offer");

        Offer storage sellOffer = offers[sellOfferId];
        Offer storage buyOffer = offers[buyOfferId];
        require(sellOffer.side == Side.Sell && buyOffer.side == Side.Buy, "Expected a sell and a buy offer");
        require(sellOffer.remainingWh > 0 && buyOffer.remainingWh > 0, "Offer already filled");
        require(sellOffer.period == buyOffer.period, "Offers from different periods");

        address seller = sellOffer.household;
        address buyer = buyOffer.household;
        require(seller != buyer, "Households cannot trade with themselves");

        uint256 tradePricePerWh;
        if (pricingMode == PricingMode.PairMidpoint) {
            require(buyOffer.pricePerWh >= sellOffer.pricePerWh, "Buy price is below sell price");
            tradePricePerWh = sellOffer.pricePerWh + (buyOffer.pricePerWh - sellOffer.pricePerWh) / 2;
        } else {
            tradePricePerWh = fixedPricePerWh;
        }

        uint256 quantityWh = sellOffer.remainingWh < buyOffer.remainingWh
            ? sellOffer.remainingWh
            : buyOffer.remainingWh;

        require(quantityWh <= creditsOf[buyer] / tradePricePerWh, "Insufficient credits");
        uint256 totalCredits = quantityWh * tradePricePerWh;

        sellOffer.remainingWh -= quantityWh;
        buyOffer.remainingWh -= quantityWh;
        creditsOf[buyer] -= totalCredits;
        creditsOf[seller] += totalCredits;

        currentDayLocalWh += quantityWh;
        currentDayLocalCredits += totalCredits;

        emit TradeSettled(
            sellOfferId,
            buyOfferId,
            sellOffer.period,
            seller,
            buyer,
            quantityWh,
            tradePricePerWh,
            totalCredits
        );
    }

    function publishDailyStats(uint256 day)
        external
        returns (uint256 enrolledShareBps_, uint256 avgLocalPricePerWh_)
    {
        require(msg.sender == deployer || isHousehold[msg.sender], "Unauthorized");
        require(!dailyStats[day].published, "Day already published");

        enrolledShareBps_ = (enrolledCount * 10_000) / totalHouseholds;
        avgLocalPricePerWh_ = currentDayLocalWh > 0 ? (currentDayLocalCredits / currentDayLocalWh) : lastLocalPricePerWh;

        lastLocalPricePerWh = avgLocalPricePerWh_;
        currentDayLocalWh = 0;
        currentDayLocalCredits = 0;

        dailyStats[day] = DailyStats({
            enrolledCount: enrolledCount,
            totalHouseholds: totalHouseholds,
            enrolledShareBps: enrolledShareBps_,
            avgLocalPricePerWh: avgLocalPricePerWh_,
            published: true
        });

        emit DailyStatsPublished(day, enrolledCount, totalHouseholds, enrolledShareBps_, avgLocalPricePerWh_);
    }
}
